"""v0.7.27: a rendered path component never starts with "." (a hidden name on the NAS and to Plex).

Example: Full Auto renamed three files "{artist} - {title}" with the artist ".38 Special" to
".38 Special - Hold On Loosely.mp3" (and one earlier ".38 Special - Rockin' Into the Night.mp3").
The library is on a QNAP NAS shared over SMB and Plex runs on the NAS: a name that starts with "."
is hidden there, and plex.sync reported ``not_in_plex``. Each leading dot is now written as U+2024
ONE DOT LEADER, the look-alike ``repair_lookalike_punctuation`` reads back as ".".
"""

from __future__ import annotations

from pathlib import Path, PureWindowsPath

import pytest

from beatneat.application.metadata_comparison import repair_lookalike_punctuation
from beatneat.application.proposal_quality import (
    artist_identity_similarity,
    assess_filename_proposal,
    explicit_filename_identity,
)
from beatneat.domain.naming import (
    NamingError,
    NamingMetadata,
    NamingPlanRequest,
    place_rendered_mp3_path,
    plan_relative_mp3_paths,
    render_relative_media_path,
    render_relative_mp3_path,
    sanitize_windows_segment,
    visible_path_component,
    windows_media_paths_equivalent,
    with_visible_filename,
)

DOT = "\N{ONE DOT LEADER}"
ARTIST_TITLE = "{artist} - {title}.mp3"


def _metadata(**changes: object) -> NamingMetadata:
    values: dict[str, object] = {
        "album_artist": ".38 Special",
        "album": "Wild-Eyed Southern Boys",
        "title": "Hold On Loosely",
        "disc_number": 1,
        "disc_total": 1,
        "track_number": 3,
        "track_total": 9,
        "artist": ".38 Special",
    }
    values.update(changes)
    return NamingMetadata(**values)  # type: ignore[arg-type]


def test_the_production_artist_renders_a_visible_filename() -> None:
    rendered = render_relative_mp3_path(ARTIST_TITLE, _metadata())

    assert rendered == PureWindowsPath(f"{DOT}38 Special - Hold On Loosely.mp3")
    assert not rendered.name.startswith(".")
    # The filename still names ".38 Special" once its look-alike is read back.
    assert repair_lookalike_punctuation(rendered.stem) == ".38 Special - Hold On Loosely"


def test_the_typographic_title_of_the_earlier_file_is_visible_too() -> None:
    rendered = render_relative_media_path(
        ARTIST_TITLE,
        _metadata(title="Rockin\N{RIGHT SINGLE QUOTATION MARK} Into the Night"),
        source_suffix=".mp3",
    )

    assert (
        rendered.name
        == f"{DOT}38 Special - Rockin\N{RIGHT SINGLE QUOTATION MARK} Into the Night.mp3"
    )


@pytest.mark.parametrize(
    ("template", "changes", "expected"),
    [
        # A run of dots keeps each dot (Trail of Dead, 11 production files).
        (
            ARTIST_TITLE,
            {"artist": "...And You Will Know Us by the Trail of Dead", "title": "Relative Ways"},
            f"{DOT * 3}And You Will Know Us by the Trail of Dead - Relative Ways.mp3",
        ),
        # A leading title under "Title - Artist" (27 production files).
        (
            "{title} - {artist}.mp3",
            {"artist": "Britney Spears", "title": "...Baby One More Time"},
            f"{DOT * 3}Baby One More Time - Britney Spears.mp3",
        ),
        (
            "{title} - {artist}.mp3",
            {"artist": "Dead Poet Society", "title": ".CoDA."},
            f"{DOT}CoDA - Dead Poet Society.mp3",
        ),
    ],
)
def test_a_leading_dot_run_is_written_with_one_dot_leader_each(
    template: str, changes: dict[str, object], expected: str
) -> None:
    rendered = render_relative_mp3_path(template, _metadata(**changes))

    assert rendered.name == expected


def test_folder_components_are_visible_too() -> None:
    """175 production files would render a hidden album folder ("...And Out Come The Wolves")."""

    rendered = render_relative_mp3_path(
        "{album_artist}/{album}/{disc_track} - {title}.mp3",
        _metadata(
            album_artist="Rancid", album="...And Out Come the Wolves", title="Roots Radicals"
        ),
    )

    assert rendered == PureWindowsPath(
        f"Rancid/{DOT * 3}And Out Come the Wolves/01-03 - Roots Radicals.mp3"
    )
    assert not any(part.startswith(".") for part in rendered.parts)


def test_a_template_literal_that_starts_with_a_dot_is_visible() -> None:
    rendered = render_relative_mp3_path(".hidden/{artist} - {title}.mp3", _metadata(artist="Toto"))

    assert rendered.parts[0] == f"{DOT}hidden"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (".", "_"),
        ("..", "_"),
        ("...", "_"),
        (". .", "_"),
        (" .38 Special ", f"{DOT}38 Special"),
        (".38 Special.", f"{DOT}38 Special"),
        ("NUL.txt", "_NUL.txt"),
        (".CON", f"{DOT}CON"),
        ("Jr.", "Jr"),
        ("Mr. Mister", "Mr. Mister"),
        (f"{DOT}38 Special", f"{DOT}38 Special"),
    ],
)
def test_dot_reserved_and_trailing_rules_stay_correct(value: str, expected: str) -> None:
    assert sanitize_windows_segment(value) == expected
    # Idempotent: a rendered component is its own canonical form.
    assert sanitize_windows_segment(expected) == expected


def test_a_collision_suffix_keeps_the_visible_name() -> None:
    existing = (PureWindowsPath(f"{DOT}38 Special - Hold On Loosely.mp3"),)

    planned = plan_relative_mp3_paths(
        ARTIST_TITLE,
        (NamingPlanRequest("a", _metadata()), NamingPlanRequest("b", _metadata())),
        existing_paths=existing,
    )

    assert [str(item.relative_path) for item in planned] == [
        f"{DOT}38 Special - Hold On Loosely (2).mp3",
        f"{DOT}38 Special - Hold On Loosely (3).mp3",
    ]
    assert all(item.had_collision for item in planned)


def test_a_kept_hidden_filename_gets_its_visible_spelling() -> None:
    kept = render_relative_media_path(
        ARTIST_TITLE,
        _metadata(),
        source_suffix=".mp3",
        kept_filename=".38 Special - Hold On Loosely.mp3",
    )
    visible = render_relative_media_path(
        ARTIST_TITLE,
        _metadata(),
        source_suffix=".mp3",
        kept_filename="Some Other Kept Name.mp3",
    )

    assert kept.name == f"{DOT}38 Special - Hold On Loosely.mp3"
    assert visible.name == "Some Other Kept Name.mp3"


def test_a_shortened_flat_name_in_a_deep_folder_stays_visible() -> None:
    folder = PureWindowsPath(*(f"Folder {index:02d} " + "x" * 20 for index in range(7)))
    rendered = render_relative_mp3_path(
        ARTIST_TITLE, _metadata(title="Hold On Loosely" + " and more words" * 6)
    )

    placed = place_rendered_mp3_path(
        current_relative_path=folder / "old.mp3", rendered_path=rendered
    )

    assert placed.name.startswith(f"{DOT}38 Special")
    assert len(str(placed)) <= 240


def test_with_visible_filename_changes_only_a_hidden_file_name() -> None:
    hidden = PureWindowsPath("Main Library/.hidden folder/.38 Special - Hold On Loosely.mp3")

    assert with_visible_filename(hidden) == PureWindowsPath(
        f"Main Library/.hidden folder/{DOT}38 Special - Hold On Loosely.mp3"
    )
    plain = PureWindowsPath("Main Library/38 Special/Hold On Loosely.mp3")
    assert with_visible_filename(plain) == plain
    assert visible_path_component("Mr. Mister.mp3") == "Mr. Mister.mp3"
    with pytest.raises(TypeError):
        with_visible_filename("x.mp3")  # type: ignore[arg-type]
    with pytest.raises(NamingError):
        with_visible_filename(PureWindowsPath())


def test_the_hidden_and_visible_names_are_different_paths() -> None:
    """A rename from the hidden name is a change, and the visible name is stable afterwards."""

    hidden = PureWindowsPath(".38 Special - Hold On Loosely.mp3")
    rendered = render_relative_mp3_path(ARTIST_TITLE, _metadata())

    assert not windows_media_paths_equivalent(hidden, rendered)
    assert windows_media_paths_equivalent(
        rendered, render_relative_mp3_path(ARTIST_TITLE, _metadata())
    )


def test_filename_identity_still_reads_the_act_from_the_visible_name() -> None:
    path = Path(f"{DOT}38 Special - Hold On Loosely.mp3")

    identity = explicit_filename_identity(path)

    assert identity is not None
    artist, title = identity
    assert repair_lookalike_punctuation(artist) == ".38 Special"
    assert title == "Hold On Loosely"
    assert artist_identity_similarity(artist, ".38 Special") == 1.0
    assert (
        assess_filename_proposal(path, title="Hold On Loosely", artist=".38 Special").state
        == "agrees"
    )
