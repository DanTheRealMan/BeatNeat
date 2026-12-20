"""Safe Windows naming and dry-run path planning tests."""

from pathlib import PureWindowsPath

import pytest

import beatneat.domain.naming as naming
from beatneat.domain.naming import (
    NamingError,
    NamingMetadata,
    NamingPlanRequest,
    place_rendered_mp3_path,
    plan_relative_mp3_paths,
    render_relative_mp3_path,
    sanitize_windows_segment,
    windows_media_paths_equivalent,
)


def test_default_template_renders_album_artist_album_disc_track_and_title() -> None:
    metadata = NamingMetadata(
        album_artist="New Order",
        album="Power, Corruption & Lies",
        title="Age of Consent",
        disc_number=1,
        disc_total=2,
        track_number=3,
        track_total=8,
    )

    rendered = render_relative_mp3_path(
        "{album_artist}/{album}/{disc_track} - {title}.mp3",
        metadata,
    )

    assert rendered == PureWindowsPath(
        "New Order/Power, Corruption & Lies/01-03 - Age of Consent.mp3"
    )


def test_title_artist_template_uses_distinct_track_artist() -> None:
    metadata = NamingMetadata(
        album_artist="Various Artists",
        album="A Compilation",
        title="Ceremony",
        disc_number=1,
        disc_total=1,
        track_number=4,
        track_total=12,
        artist="New Order",
    )

    rendered = render_relative_mp3_path("{title} - {artist}.mp3", metadata)

    assert rendered == PureWindowsPath("Ceremony - New Order.mp3")


def test_flat_filename_stays_in_current_folder_while_folder_template_reorganizes() -> None:
    current = PureWindowsPath("Incoming/Needs Review/old-name.mp3")

    flat = place_rendered_mp3_path(
        current_relative_path=current,
        rendered_path=PureWindowsPath("New Artist - New Title.mp3"),
    )
    grouped = place_rendered_mp3_path(
        current_relative_path=current,
        rendered_path=PureWindowsPath("New Artist/New Album/01 - New Title.mp3"),
    )

    assert flat == PureWindowsPath("Incoming/Needs Review/New Artist - New Title.mp3")
    assert grouped == PureWindowsPath("New Artist/New Album/01 - New Title.mp3")


def test_windows_media_path_comparison_ignores_case_and_unicode_composition() -> None:
    assert windows_media_paths_equivalent(
        PureWindowsPath("Incoming/Caf\N{LATIN SMALL LETTER E WITH ACUTE}.mp3"),
        PureWindowsPath("incoming/Cafe\N{COMBINING ACUTE ACCENT}.MP3"),
    )


def test_common_presets_are_closed_ordered_and_custom_templates_remain_custom() -> None:
    assert tuple(preset.preset_id for preset in naming.NAMING_PRESETS) == (
        "album-disc-track-title",
        "title-artist",
        "artist-title",
        "artist-album-disc-track-title",
        "album-title",
        "disc-track-artist-title",
        "album-year-disc-track-title",
        "year-album-disc-track-title",
        "letter-album-year-disc-track-title",
    )
    requested = naming.naming_preset_for_template("{title} - {artist}.mp3")
    assert requested is not None
    assert requested.label == "Title - Artist"  # 0.8.37 (part LE): no extension
    assert naming.naming_preset_for_template("{album}/{title}.mp3") is None
    assert len({preset.template for preset in naming.NAMING_PRESETS}) == len(naming.NAMING_PRESETS)


def test_renderer_sanitizes_windows_device_names_and_forbidden_characters() -> None:
    metadata = NamingMetadata(
        album_artist="CON",
        album="Bad:Album.",
        title="AUX? <Song>",
        disc_number=1,
        disc_total=1,
        track_number=3,
        track_total=8,
    )

    rendered = render_relative_mp3_path(
        "{album_artist}/{album}/{disc_track} - {title}.mp3",
        metadata,
    )

    assert rendered == PureWindowsPath("_CON/Bad_Album/01-03 - AUX_ _Song_.mp3")
    assert sanitize_windows_segment("NUL.txt") == "_NUL.txt"
    assert sanitize_windows_segment("trailing. ") == "trailing"


@pytest.mark.parametrize(
    "template",
    (
        "C:/{title}.mp3",
        "/{title}.mp3",
        "../{title}.mp3",
        "{title.__class__}.mp3",
        "{title!r}.mp3",
        "{title:>20}.mp3",
        "{unknown}.mp3",
    ),
)
def test_renderer_rejects_executable_absolute_or_traversal_templates(template: str) -> None:
    metadata = NamingMetadata(
        album_artist=None,
        album=None,
        title="Safe",
        disc_number=None,
        disc_total=None,
        track_number=1,
        track_total=None,
    )

    with pytest.raises(NamingError):
        render_relative_mp3_path(template, metadata)


def test_path_planner_exposes_deterministic_case_insensitive_collision_suffixes() -> None:
    metadata = NamingMetadata(
        album_artist="New Order",
        album="Power, Corruption & Lies",
        title="Age of Consent",
        disc_number=1,
        disc_total=1,
        track_number=3,
        track_total=8,
    )
    template = "{album_artist}/{album}/{disc_track} - {title}.mp3"
    requested = PureWindowsPath("New Order/Power, Corruption & Lies/01-03 - Age of Consent.mp3")

    planned = plan_relative_mp3_paths(
        template,
        (
            NamingPlanRequest(source_key="track-a", metadata=metadata),
            NamingPlanRequest(source_key="track-b", metadata=metadata),
        ),
        existing_paths=(
            PureWindowsPath("NEW ORDER/POWER, CORRUPTION & LIES/01-03 - AGE OF CONSENT.MP3"),
        ),
    )

    assert tuple(item.source_key for item in planned) == ("track-a", "track-b")
    assert tuple(item.requested_relative_path for item in planned) == (requested, requested)
    assert tuple(item.relative_path for item in planned) == (
        requested.with_name("01-03 - Age of Consent (2).mp3"),
        requested.with_name("01-03 - Age of Consent (3).mp3"),
    )
    assert tuple(item.collision_index for item in planned) == (2, 3)
    assert all(item.had_collision for item in planned)


def _long_text(length: int) -> str:
    words = " ".join(f"Word{index:03d}" for index in range(length // 8 + 1))
    return words[:length].rstrip()


def _long_album_metadata(**overrides: object) -> NamingMetadata:
    values: dict[str, object] = {
        "album_artist": "Synthetic Artist",
        "album": _long_text(600),
        "title": "Short Song",
        "disc_number": 1,
        "disc_total": 1,
        "track_number": 2,
        "track_total": 10,
        "artist": "Synthetic Artist",
    }
    values.update(overrides)
    return NamingMetadata(**values)  # type: ignore[arg-type]


def test_unused_over_long_album_does_not_block_a_filename_only_template() -> None:
    metadata = _long_album_metadata()
    assert len(metadata.album or "") >= 599

    rendered = naming.render_relative_media_path(
        "{artist} - {title}.mp3", metadata, source_suffix=".mp3"
    )

    assert rendered == PureWindowsPath("Synthetic Artist - Short Song.mp3")


def test_over_long_album_folder_is_shortened_deterministically_at_a_word_break() -> None:
    metadata = _long_album_metadata()
    template = "{album_artist}/{album}/{disc_track} - {title}.mp3"

    rendered = render_relative_mp3_path(template, metadata)

    assert rendered == render_relative_mp3_path(template, metadata)
    album_folder = rendered.parts[1]
    assert rendered.parts[0] == "Synthetic Artist"
    assert rendered.name == "01-02 - Short Song.mp3"
    assert len(str(rendered)) <= 240
    assert (metadata.album or "").startswith(album_folder)
    assert (metadata.album or "")[len(album_folder)] == " "
    assert len(album_folder) > 150
    # The tag value itself is never shortened.
    assert len(metadata.album or "") >= 599


def test_over_long_title_keeps_room_for_staging_names_beside_the_file() -> None:
    metadata = _long_album_metadata(title=_long_text(600))

    rendered = render_relative_mp3_path("{artist} - {title}.mp3", metadata)

    assert rendered.name.startswith("Synthetic Artist - Word000 Word001")
    assert len(rendered.name) <= 180
    # The longest sibling: ".{stem}.{64-hex manifest}.stage.mp3".
    assert len(f".{rendered.stem}.{'0' * 64}.stage.mp3") <= 255
    assert sanitize_windows_segment(rendered.name) == rendered.name


def test_every_over_long_field_shares_one_cap_and_each_component_stays_sanitized() -> None:
    metadata = _long_album_metadata(album_artist=_long_text(300), title=_long_text(450))

    rendered = render_relative_mp3_path("{album_artist}/{album}/{title}.mp3", metadata)

    assert len(str(rendered)) <= 240
    assert all(sanitize_windows_segment(part) == part for part in rendered.parts)
    assert all(part for part in rendered.parts)


def test_kept_filename_is_never_shortened_and_folders_fit_around_it() -> None:
    metadata = _long_album_metadata(title=_long_text(600))
    kept = "Kept Current Name " + "x" * 180 + ".MP3"

    folder = naming.render_relative_media_path(
        "{album_artist}/{album}/{disc_track} - {title}.mp3",
        metadata,
        source_suffix=".mp3",
        kept_filename=kept,
    )
    flat = naming.render_relative_media_path(
        "{artist} - {title}.mp3", metadata, source_suffix=".mp3", kept_filename=kept
    )

    assert folder.name == kept
    assert len(str(folder)) <= 240
    assert folder.parts[0] == "Synthetic Artist"
    assert (metadata.album or "").startswith(folder.parts[1])
    assert flat == PureWindowsPath(kept)
    with pytest.raises(NamingError):
        naming.render_relative_media_path(
            "{artist} - {title}.mp3", metadata, source_suffix=".mp3", kept_filename="a/b.mp3"
        )
    with pytest.raises(NamingError):
        naming.render_relative_media_path(
            "{artist} - {title}.mp3", metadata, source_suffix=".m4a", kept_filename="b.mp3"
        )


def test_flat_filename_in_a_deep_current_folder_is_shortened_to_fit() -> None:
    current = PureWindowsPath("Deep " + "d" * 150, "old.mp3")
    rendered = render_relative_mp3_path(
        "{artist} - {title}.mp3", _long_album_metadata(title=_long_text(150))
    )

    placed = place_rendered_mp3_path(current_relative_path=current, rendered_path=rendered)

    assert placed.parent == current.parent
    assert len(str(placed)) <= 240
    assert placed.suffix == ".mp3"
    assert rendered.stem.startswith(placed.stem)


def test_template_literals_that_cannot_fit_still_fail_closed() -> None:
    with pytest.raises(NamingError, match="length limit"):
        render_relative_mp3_path("L" * 250 + " {title}.mp3", _long_album_metadata())


def test_placement_keeps_a_filename_that_only_changes_apostrophe_style() -> None:
    current = PureWindowsPath("The Asters - Don\N{RIGHT SINGLE QUOTATION MARK}t Leave.mp3")
    cosmetic = PureWindowsPath("The Asters - Don't Leave.mp3")
    assert place_rendered_mp3_path(current_relative_path=current, rendered_path=cosmetic) == current
    different = PureWindowsPath("The Asters - Don't Stay.mp3")
    assert (
        place_rendered_mp3_path(current_relative_path=current, rendered_path=different) == different
    )
