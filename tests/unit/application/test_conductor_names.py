"""Select one conductor spelling without inferring an identity from similar names."""

from dataclasses import replace

import pytest

from beatneat.application.conductor_names import AmbiguousConductorName
from beatneat.db.artist_name_repository import ArtistNameAuthorityStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.artist_names import artist_spelling_key
from beatneat.providers.musicbrainz_works import ConductorEvidence

ARTIST = "33333333-3333-4333-8333-333333333333"
OTHER = "44444444-4444-4444-8444-444444444444"
READY = ConductorEvidence(
    "ready", "b" * 64, True, name="Mira Dahl", artist_id=ARTIST, credited_name="M. Dahl"
)


@pytest.fixture
def names(tmp_path):
    from beatneat.application.conductor_names import conductor_name

    sessions = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    store = ArtistNameAuthorityStore(sessions)

    def lookup(credit=READY):
        with sessions() as session:
            return conductor_name(session, credit)

    def record(name, artist_id=ARTIST):
        assert (
            store.record(
                [(artist_spelling_key(name), name, "musicbrainz", artist_id, None)],
                operation_id="a" * 32,
            )
            == 1
        )

    def override(name):
        store.set_override(artist_spelling_key(name), name)

    return lookup, record, override


@pytest.mark.parametrize(
    ("canonical", "credited", "expected"),
    [
        ("Mira Dahl", "M. Dahl", "Mira Dahl"),
        ("Мира Даль", "Mira Dahl", "Mira Dahl"),
        ("小林 明", "Akira Kobayashi", "Akira Kobayashi"),
        ("Mira Dahl", "Мира Даль", "Mira Dahl"),
        ("Мира Даль", "\u041c. Даль", "Мира Даль"),
        ("Мира Даль", None, "Мира Даль"),
    ],
)
def test_canonical_except_for_a_latin_credit_with_another_script(
    names, canonical, credited, expected
):
    lookup, _, _ = names
    result = lookup(replace(READY, name=canonical, credited_name=credited))
    assert result.value == expected


def test_one_library_spelling_needs_the_exact_id_and_wins_over_the_fallback(names):
    lookup, record, override = names
    record("MIRA DAHL", OTHER)
    override("Mira DAHL")
    assert lookup().value == "Mira Dahl"
    record("Mira von Dahl")
    assert lookup().value == "Mira von Dahl"
    assert lookup(replace(READY, name="Мира Даль")).value == "Mira von Dahl"


def test_conflicting_id_spellings_require_review_unless_one_override_wins(names):
    lookup, record, override = names
    record("Mira von Dahl")
    record("Mira Dahl")
    with pytest.raises(AmbiguousConductorName):
        lookup()
    override("Mira DAHL")
    assert lookup().value == "Mira DAHL"
    override("Mira von DAHL")
    with pytest.raises(AmbiguousConductorName):
        lookup()


def test_name_only_override_must_match_a_whole_canonical_or_credited_key(names):
    lookup, _, override = names
    override("M. DÁHL")
    override("DAHL")
    override("Mira Dahl Orchestra")
    assert lookup().value == "Mira Dahl"
    override("M. DAHL")
    assert lookup(replace(READY, credited_name="M\u2024 Dahl")).value == "M. DAHL"
    override("Mira DAHL")
    with pytest.raises(AmbiguousConductorName):
        lookup()


def test_exact_id_override_precedes_a_name_only_override(names):
    lookup, record, override = names
    record("Mira von Dahl")
    override("Mira von DAHL")
    override("Mira DAHL")
    assert lookup().value == "Mira von DAHL"


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "conflict"},
        {"artist_id": None},
        {"artist_id": "invalid"},
        {"name": "Various Artists"},
        {"name": "bad\x00name"},
        {"credited_name": "\ufffd"},
    ],
)
def test_damaged_or_unresolved_credits_cannot_supply_a_spelling(names, changes):
    lookup, _, _ = names
    assert lookup(replace(READY, **changes)) is None
