"""0.7.90 (part B): generated text covers draw every letter, show the reviewer's texts, and can be
artist-only or album-only.

Examples:
(a) the covers drew empty boxes for accented and Cyrillic letters: Pillow's bundled font
    (Aileron) has Basic Latin only. Text it covers is drawn exactly as before; other text with
    the first installed font that covers it, letter by letter with the next font when none does;
(b) they used the file's accented tags even when the reviewer passed an ASCII spelling: the
    texts the reviewer passes now win on the cover;
(c) they could not be artist-only (the file's title was used), which is wrong for a cover an
    act's loose tracks share: ``generated_text`` / ``representative_generated_cover_text``
    (album_and_artist, artist_only, album_only).
No network; the font tests use the fonts installed on the machine and skip without any.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw
from tests.unit.automation.test_v0786_representative_covers import _generated_only, seeded

from beatneat.application.representative_artwork import (
    GENERATED_TEXT_CHOICES,
    RepresentativeQuery,
)
from beatneat.automation.service import AutomationService
from beatneat.providers import generated_cover
from beatneat.providers.generated_cover import (
    GeneratedCoverSpec,
    installed_fallback_fonts,
    render_generated_cover,
)

_FONTS = installed_fallback_fonts()
needs_fonts = pytest.mark.skipif(not _FONTS, reason="no installed fallback font on this machine")
__all__ = ["seeded"]


def test_text_the_bundled_font_covers_keeps_the_bundled_font() -> None:
    family = generated_cover._family_for("Whereever I Go Justin Webb 2004")
    assert family.sources == (generated_cover._BUNDLED,)
    assert not generated_cover._covers(generated_cover._BUNDLED, "é")
    assert not generated_cover._covers(generated_cover._BUNDLED, "Д")
    spec = GeneratedCoverSpec.of(album="Whereever I Go", artist="Justin Webb", date="2004")
    assert render_generated_cover(spec) == render_generated_cover(spec)


@needs_fonts
@pytest.mark.parametrize(
    ("album", "artist"),
    [("Café del Mar", "Zhané"), ("Кино", "Группа крови"), ("Ψυχή", "Μαρινέλλα")],
)
def test_accented_cyrillic_and_greek_letters_are_drawn_with_an_installed_font(
    album: str, artist: str
) -> None:
    family = generated_cover._family_for(f"{album} {artist}")
    source = family.sources[0]
    assert source.path is not None
    for character in set(album + artist):
        assert generated_cover._covers(source, character), character
    data = render_generated_cover(GeneratedCoverSpec.of(album=album, artist=artist, date="1999"))
    with Image.open(BytesIO(data)) as image:
        assert image.size == (1000, 1000)


@needs_fonts
def test_a_letter_no_single_font_has_is_drawn_by_the_next_font() -> None:
    latin = next(
        (
            generated_cover._FontSource(path)
            for path in _FONTS
            if generated_cover._covers(generated_cover._FontSource(path), "é")
        ),
        None,
    )
    if latin is None:
        pytest.skip("no installed font with accented Latin letters")
    family = generated_cover._Family((generated_cover._BUNDLED, latin))
    face = family.face(60)
    runs = face.runs("Beyoncé Knowles")
    assert runs[0] == (0, "Beyonc") and runs[1][0] == 1 and runs[1][1].startswith("é")
    image = Image.new("RGB", (800, 200), (0, 0, 0))
    draw = ImageDraw.Draw(image)
    width = face.width(draw, "Beyoncé Knowles")
    assert width == pytest.approx(
        sum(draw.textlength(part, font=face.font(index)) for index, part in runs)
    )
    face.draw(draw, 10, 20, "Beyoncé Knowles", stroke=0)
    assert image.getbbox() is not None


def _query(**changes: Any) -> RepresentativeQuery:
    values: dict[str, Any] = {
        "title": "Crazy in Love",
        "artist": "Beyoncé feat. Jay-Z",
        "album": "Dangerously in Love",
        "album_artist": "Beyoncé",
        "date": "2003-06-23",
    }
    values.update(changes)
    return RepresentativeQuery(**values)


def test_the_reviewers_texts_win_on_the_cover() -> None:
    assert _query().generated_cover_texts() == ("Dangerously in Love", "Beyoncé", "2003-06-23")
    # The reviewer's ASCII spelling of the act wins over the file's accented album artist.
    reviewer = _query(artist="Beyonce", reviewer_fields=frozenset({"artist"}))
    assert reviewer.generated_cover_texts()[1] == "Beyonce"
    renamed = _query(
        album="Dangerously In Love (Remastered)",
        reviewer_fields=frozenset({"album"}),
    )
    assert renamed.generated_cover_texts()[0] == "Dangerously In Love (Remastered)"
    # Without an album the title is the headline, as in 0.7.86.
    assert _query(album=None).generated_cover_texts()[0] == "Crazy in Love"


def test_artist_only_and_album_only_covers() -> None:
    assert set(GENERATED_TEXT_CHOICES) == {"album_and_artist", "artist_only", "album_only"}
    loose = _query(album=None, generated_text="artist_only")
    # The act alone: never the file's title, no year (a cover an act's tracks share).
    assert loose.generated_cover_texts() == ("Beyoncé", "", None)
    passed = _query(
        artist="Beyonce", reviewer_fields=frozenset({"artist"}), generated_text="artist_only"
    )
    assert passed.generated_cover_texts() == ("Beyonce", "", None)
    assert _query(generated_text="album_only").generated_cover_texts() == (
        "Dangerously in Love",
        "",
        "2003-06-23",
    )
    # An artist-only cover without an act falls back to the album.
    assert _query(
        artist=None, album_artist=None, generated_text="artist_only"
    ).generated_cover_texts()[0] == ("Dangerously in Love")
    with pytest.raises(ValueError, match="generated_text"):
        _query(generated_text="title_only")
    # A non-default choice is part of the remembered discovery's context.
    assert _query().context_id() != _query(generated_text="artist_only").context_id()
    assert _query().context_id() == _query(reviewer_fields=frozenset({"artist"})).context_id()


def _generated_candidate(result: dict[str, Any]) -> dict[str, Any]:
    return next(item for item in result["candidates"] if item["generated"])


def test_the_operation_draws_the_reviewers_text_and_the_chosen_layout(
    seeded: Any, tmp_path: Path
) -> None:
    service = AutomationService.open(seeded.app_paths)
    try:
        _generated_only(service)
        path = seeded.values_track
        default = service.discover_representative_artwork(path)
        assert default["generated_text"] == "album_and_artist"
        spec = GeneratedCoverSpec.from_url(_generated_candidate(default)["image_url"])
        assert spec.album == "Former Album" and spec.artist == "Former Act"

        ascii_artist = service.invoke(
            "artwork.discover_representative",
            {
                "path": str(path),
                "reviewer_values": {"artist": "Values Artiste"},
                "generated_text": "artist_only",
            },
        )
        spec = GeneratedCoverSpec.from_url(_generated_candidate(ascii_artist)["image_url"])
        assert (spec.album, spec.artist, spec.year) == ("Values Artiste", "", None)
        assert ascii_artist["generated_text"] == "artist_only"

        service.update_settings({"representative_generated_cover_text": "album_only"})
        album_only = service.discover_representative_artwork(path)
        spec = GeneratedCoverSpec.from_url(_generated_candidate(album_only)["image_url"])
        assert (spec.album, spec.artist) == ("Former Album", "")
        with pytest.raises(ValueError, match="generated_text"):
            service.discover_representative_artwork(path, generated_text="everything")
    finally:
        service.close()
