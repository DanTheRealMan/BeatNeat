"""Album folders can show the release everyone approved without changing the tags."""

from dataclasses import replace

import pytest

from beatneat.domain.naming import (
    NamingError,
    NamingMetadata,
    album_parts_of_folder,
    render_relative_mp3_path,
    validate_naming_template,
)
from beatneat.domain.naming_parts import (
    PARTS_BY_NAME,
    AlbumParts,
    insert_part,
    parse_naming_pattern,
)

PATTERN = "{album_artist}/{album}< ({edition})>< [{release_type}]>/{title}.mp3"
SONG = NamingMetadata("The Alders", "North Pier", "Sunrise", None, None, 1, 9)


@pytest.mark.parametrize(
    ("edition", "kind", "name"),
    [
        ("2012 remaster", "Live", "North Pier (2012 remaster) [Live]"),
        ("2012 remaster", None, "North Pier (2012 remaster)"),
        (None, "Album", "North Pier [Album]"),
        (None, None, "North Pier"),
    ],
)
def test_independent_optional_folder_parts(edition, kind, name):
    validate_naming_template(PATTERN)
    parts = AlbumParts(edition=edition, release_type=kind)
    named = replace(SONG, album_parts=parts)
    assert render_relative_mp3_path(PATTERN, named).parts == ("The Alders", name, "Sunrise.mp3")
    assert named.album == "North Pier"
    found = album_parts_of_folder(parse_naming_pattern(PATTERN), SONG, ("The Alders", name))
    assert found == replace(parts, folder=("The Alders", name))


def test_optional_level_and_clean_one_component():
    template = "<{release_type}/>{album}/<{edition}/>{title}.mp3"
    with_both = AlbumParts(edition="2000/01: EU", release_type="EP")
    assert render_relative_mp3_path(template, replace(SONG, album_parts=with_both)).parts == (
        "EP",
        "North Pier",
        "2000_01_ EU",
        "Sunrise.mp3",
    )
    assert render_relative_mp3_path(template, replace(SONG, album_parts=AlbumParts())).parts == (
        "North Pier",
        "Sunrise.mp3",
    )


@pytest.mark.parametrize("name", ("edition", "release_type"))
def test_part_goes_only_in_folders_even_if_a_separator_can_disappear(name):
    field = "{" + name + "}"
    for template in (
        "{album}/<" + field + " - >{title}.mp3",
        "{album}< " + field + "><{year}/>{title}.mp3",
        "{album}/<" + field + "><{artist}/>{title}.mp3",
        "{album}/" + field + " {title}.mp3",
    ):
        with pytest.raises(NamingError, match="folder"):
            validate_naming_template(template)
    with pytest.raises(NamingError, match="can be missing"):
        validate_naming_template(field + "/{title}.mp3")
    for before in ("{title}.mp3", "{album}/{title}.mp3", "{album_artist}/{album} - {title}.mp3"):
        after, _ = insert_part(before, len(before), PARTS_BY_NAME[name])
        validate_naming_template(after)
        assert name in parse_naming_pattern(after).folder_fields


@pytest.mark.parametrize(
    "template",
    [
        "<{release_type}/>{title}.mp3",
        "<{year}/>{title}.mp3",
        "{album_artist}/<{year}/>{title}.mp3",
        "{album_artist}/<{year}/>{album} - {title}.mp3",
        "{album_artist}/{album}<{year}/>{title}.mp3",
    ],
)
def test_picker_keeps_an_optional_last_slash_valid(template: str) -> None:
    validate_naming_template(template)
    result, cursor = insert_part(template, len(template), PARTS_BY_NAME["edition"])
    validate_naming_template(result)
    assert "{edition}" in result[:cursor]
    assert result[cursor:] in template


@pytest.mark.parametrize(
    ("primary", "secondary", "expected"),
    [
        ("single", ["Remix", "Soundtrack", "Compilation", "Live"], "Live"),
        ("Album", ["Remix", "Compilation", "Soundtrack"], "Compilation"),
        ("EP", ["Remix", "Soundtrack"], "Soundtrack"),
        ("Album", ["Remix"], "Remix"),
        ("EP", ["Demo"], "EP"),
        ("Single", [], "Single"),
        ("Other", [], "Other"),
        ("Broadcast", [], "Broadcast"),
        ("album", [], "Album"),
        ("Unknown", [], None),
        (None, ["Live"], "Live"),
        ("Album", "Live", None),
    ],
)
def test_release_type_is_one_english_name_in_priority_order(primary, secondary, expected):
    from beatneat.domain.release_names import release_names

    labels = release_names("same", {"primary_type": primary, "secondary_types": secondary})
    assert labels.release_type == expected


@pytest.mark.parametrize(
    ("comment", "expected", "long"),
    [
        (" c   " + "a" * 38, "c " + "a" * 38, False),
        (" c   " + "a" * 39, None, True),
        ("234" * 100, None, True),
        ("   \r\n   ", None, False),
        (" \u202eA/B\\C  : \nD\0", "A_B_C _ D", False),
        (None, None, False),
        ("  CON  ", "_CON", False),
    ],
)
def test_edition_is_a_complete_clean_comment_or_omitted(comment, expected, long):
    from beatneat.domain.release_names import release_names

    labels = release_names("same", {"disambiguation": comment})
    assert labels.edition == expected and labels.too_long == long


def test_only_the_requested_labels_have_to_agree_across_pressings():
    from beatneat.domain.album_name_rule import AlbumSong, settled_parts
    from beatneat.domain.release_names import release_names

    entry = {"disambiguation": "remaster", "primary_type": "Album"}
    first = AlbumSong(release=release_names("first", entry))
    second = AlbumSong(release=release_names("second", entry))
    result = settled_parts([first, first, first, second])
    assert (result.edition, result.release_type, result.release_note) == ("remaster", "Album", "")
    missing = settled_parts([first, first, first, AlbumSong()])
    assert missing.edition == "remaster" and missing.release_type == "Album"
    conflict = AlbumSong(release=release_names("second", {**entry, "disambiguation": "deluxe"}))
    shown = settled_parts([first, conflict])
    assert shown.edition is None and shown.release_type == "Album"


@pytest.mark.parametrize(
    ("pattern", "folders", "edition", "kind"),
    [
        (PATTERN, ("The Alders", "North Pier (Paris, 1987) [Live]"), "Paris, 1987", "Live"),
        (PATTERN, ("The Alders", "North Pier (old (UK))", "CD2"), "old (UK)", None),
        ("<{release_type}/>{album}/<{edition}/>{title}.mp3", ("EP", "North Pier", "A"), "A", "EP"),
    ],
)
def test_recognize_the_folder_pattern_after_the_research_changes(pattern, folders, edition, kind):
    found = album_parts_of_folder(parse_naming_pattern(pattern), SONG, folders)
    assert found is not None
    assert (found.edition, found.release_type) == (edition, kind)


@pytest.mark.parametrize(
    "name", ["North Pier Extra (UK)", "North Pier [Box]", "North Pier (" + "x" * 41 + ")"]
)
def test_the_label_must_fit_the_pattern_and_its_limits(name):
    assert album_parts_of_folder(parse_naming_pattern(PATTERN), SONG, ("The Alders", name)) is None


def test_the_vote_counts_known_songs_not_distinct_releases():
    from beatneat.domain.album_name_rule import AlbumSong, settled_parts
    from beatneat.domain.release_names import ReleaseNames

    a = AlbumSong(release=ReleaseNames("1", "A", "Live"))
    b = AlbumSong(release=ReleaseNames("2", "B", "Live"))
    c = AlbumSong(release=ReleaseNames("3", None, "Album"))
    result = settled_parts([a, a, a, b, c, AlbumSong()])
    assert (result.edition, result.release_type) == (None, "Live")
    result = settled_parts([a, a, b, c, AlbumSong()])
    assert (result.edition, result.release_type) == (None, "Live")


def test_note_counts_a_quarter_of_all_songs_and_no_comment_is_a_vote():
    from beatneat.domain.album_name_rule import AlbumSong, settled_parts
    from beatneat.domain.release_names import ReleaseNames

    plain = AlbumSong(release=ReleaseNames("1"))
    uk = AlbumSong(release=ReleaseNames("2", "UK"))
    same = AlbumSong(release=ReleaseNames("3", "uk"))
    unknown = AlbumSong()
    assert settled_parts([uk, same]).release_note == ""
    assert settled_parts([uk, unknown]).edition == "UK"
    tied = settled_parts([uk, plain, unknown, unknown])
    assert tied.edition is None and tied.release_note == "disputed"
    quarter = settled_parts([uk, uk, same, plain])
    assert quarter.edition == "UK" and quarter.release_note == "disputed"
    assert not settled_parts([uk, plain, unknown, unknown, unknown]).release_note
    assert not settled_parts([uk] * 4 + [plain]).release_note


@pytest.mark.parametrize("edition", [None, "Remaster", "Remaster (UK)"])
def test_a_retained_year_does_not_become_part_of_the_comment(edition):
    pattern = PATTERN.replace("{album}", "{album}< ({year})>")
    parts = AlbumParts(year="1972", edition=edition, release_type="Live")
    path = render_relative_mp3_path(pattern, replace(SONG, album_parts=parts))
    found = album_parts_of_folder(parse_naming_pattern(pattern), SONG, path.parent.parts)
    assert found == replace(parts, folder=path.parent.parts)


def test_whole_rename_keeps_a_tie_but_three_quarters_without_a_comment_drop_the_words():
    from beatneat.domain.album_name_rule import AlbumSong, parts_for_whole_album
    from beatneat.domain.release_names import ReleaseNames

    folder = AlbumParts(edition="UK", release_type="Album")
    unknown = AlbumSong(folder=folder)
    other = AlbumSong(folder=folder, release=ReleaseNames("1", "Remaster", "Live"))
    plain = AlbumSong(folder=folder, release=ReleaseNames("2", None, "EP"))
    for songs in ([unknown], [other, plain]):
        assert parts_for_whole_album(songs).values == folder.values
    result = parts_for_whole_album([plain, plain, plain, other, unknown])
    assert result.edition is None and result.release_type == "EP"


def test_different_artists_sharing_a_folder_must_agree_as_they_do_for_year():
    from beatneat.domain.album_name_rule import AlbumSong, settled_parts
    from beatneat.domain.release_names import ReleaseNames

    a = AlbumSong(year="1970", album_artist="A", release=ReleaseNames("1", "UK", "Live"))
    b = AlbumSong(year="1991", album_artist="B", release=ReleaseNames("2", "US", "EP"))
    found = settled_parts([a, a, a, b])
    assert (found.year, found.edition, found.release_type) == (None, None, None)
    assert found.release_note == "disputed"
