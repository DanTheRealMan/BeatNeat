"""Only a release preview can request a fill of the three optional release tags."""

import pytest

from beatneat.domain.tag_editor import SetTag, TagPatch


def test_release_fields_round_trip_without_exposing_them_as_editor_actions() -> None:
    values = {
        "disc_title": ["Midnight set"],
        "artist_sort": ["Alders, The"],
        "album_artist_sort": ["Pines, The"],
    }
    patch = TagPatch.from_document({"release_fill": values})
    assert patch.release_fill
    assert patch.document() == {"release_fill": values}
    assert patch.fields == tuple(sorted((key, tuple(value)) for key, value in values.items()))
    for name, text in values.items():
        with pytest.raises(ValueError):
            SetTag(field=name, value=text[0])
        with pytest.raises(ValueError):
            TagPatch.from_mapping({name: tuple(text)})
    ordinary = TagPatch.from_document({"artist": ["The Alders"]})
    assert not ordinary.release_fill
    assert ordinary.document() == {"artist": ["The Alders"]}


@pytest.mark.parametrize(
    "payload",
    [
        {"release_fill": {}},
        {"release_fill": {"title": ["Overwritten"]}},
        {"release_fill": {"disc_title": [], "artist_sort": ["Pines, The"]}},
        {"release_fill": {"disc_title": ["One", "Two"]}},
        {"release_fill": {"artist_sort": [""]}},
        {"release_fill": {"artist_sort": ["Unexpected\nline"]}},
        {"release_fill": {"disc_title": ["First"]}, "album": ["Second"]},
        {"release_fill": {"disc_title": ["First"], "custom:Example": ["Second"]}},
    ],
)
def test_release_fill_refuses_mixed_fields_removals_and_ambiguous_text(payload) -> None:
    with pytest.raises(ValueError):
        TagPatch.from_document(payload)
