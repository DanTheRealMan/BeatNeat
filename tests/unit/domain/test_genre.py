"""Genre taxonomy and contextual-consistency policy."""

import pytest

from beatneat.domain.genre import canonical_genre, select_preferred_genre


def test_specific_supported_metal_genre_beats_broad_parents() -> None:
    selection = select_preferred_genre(
        album_genres=("Rock",),
        recording_genres=("metal", "heavy metal"),
    )

    assert selection.value == "Heavy Metal"
    assert "most specific supported" in selection.reason


def test_artist_consensus_only_refines_a_supported_parent() -> None:
    refined = select_preferred_genre(
        recording_genres=("Metal",),
        artist_context=("Heavy Metal", "heavy metal", "Heavy Metal", "Rock"),
    )
    unrelated = select_preferred_genre(
        recording_genres=("Hard Rock",),
        artist_context=("Heavy Metal", "Heavy Metal", "Heavy Metal"),
    )

    assert refined.value == "Heavy Metal"
    assert "artist consensus" in refined.reason
    assert unrelated.value == "Hard Rock"


def test_album_consensus_can_supply_missing_catalog_genre() -> None:
    selection = select_preferred_genre(album_context=("Miami Bass", "miami bass"))

    assert selection.value == "Miami Bass"
    assert "album proposal consensus" in selection.reason


def test_genre_aliases_have_stable_display_spelling() -> None:
    assert canonical_genre("  hip-hop ") == "Hip Hop"
    assert canonical_genre("rhythm and blues") == "R&B"
    assert canonical_genre(None) is None


@pytest.mark.parametrize(
    ("verbose", "concise"),
    (
        ("Rock Music", "Rock"),
        ("Traditional Folk Music", "Folk"),
        ("Country Music", "Country"),
        ("Electronic Music", "Electronic"),
    ),
)
def test_verbose_catalog_genres_collapse_to_concise_tag_labels(verbose: str, concise: str) -> None:
    assert canonical_genre(verbose) == concise
