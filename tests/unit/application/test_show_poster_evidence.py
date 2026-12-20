"""An exact show identity for selecting artwork evidence."""

from __future__ import annotations

from dataclasses import replace

import pytest

from beatneat.application.show_poster_evidence import ShowPosterQuery, eligible_show_posters
from beatneat.providers.wikimedia import CommonsImage


@pytest.mark.parametrize(
    "album",
    [
        "2004-02-29 Lantern Hall, Sample City, NY",
        "2004-02-29: Lantern Hall, Sample City",
        "Lantern Hall, Sample City, 2004-02-29",
        "Live at Lantern Hall (2004-02-29)",
    ],
)
def test_concert_names_have_a_full_date_and_a_venue(album: str) -> None:
    query = ShowPosterQuery.from_album(act="The Junipers", album=album)

    assert query is not None
    assert (query.act, query.date, query.venue) == ("The Junipers", "2004-02-29", "Lantern Hall")


@pytest.mark.parametrize(
    ("act", "album"),
    [
        ("The Junipers", "Live at Lantern Hall"),
        ("The Junipers", "2004-02-29"),
        ("The Junipers", "2003-02-29 Lantern Hall"),
        ("The Junipers", "2004-02-29 Sample Woods/Private Session"),
        ("The Junipers", "2004-02-29 Live Set"),
        ("Various Artists", "2004-02-29 Lantern Hall"),
        ("", "2004-02-29 Lantern Hall"),
    ],
)
def test_incomplete_or_implausible_show_names_are_held(act: str, album: str) -> None:
    assert ShowPosterQuery.from_album(act=act, album=album) is None


@pytest.mark.parametrize(
    ("act", "date", "venue", "expected"),
    [
        ("Junipers", "2004-02-29", "Lantern Hall", True),
        ("The Junipérs", "2004-02-29", "the lantern hall", True),
        ("Junipers Tribute", "2004-02-29", "Lantern Hall", False),
        ("Junipers", "2004-02-28", "Lantern Hall", False),
        ("Junipers", "2004", "Lantern Hall", False),
        ("Junipers", "2004-02-29", "Lantern Hall Annex", False),
        ("Junipers", "2004-02-29", "", False),
    ],
)
def test_provider_show_evidence_requires_all_three_exact_facts(
    act: str, date: str, venue: str, expected: bool
) -> None:
    query = ShowPosterQuery.from_album(act="The Junipers", album="2004-02-29 Lantern Hall")

    assert query is not None
    assert query.matches(act=act, date=date, venue=venue) is expected


def _poster(**changes: object) -> CommonsImage:
    value = CommonsImage(
        title="File:Junipers - Lantern Hall - 2004-02-29 poster.jpg",
        image_url="https://upload.wikimedia.org/wikipedia/commons/a/ab/Poster.jpg",
        width=600,
        height=900,
        original_url="https://upload.wikimedia.org/wikipedia/commons/a/ab/Poster.jpg",
        original_width=600,
        original_height=900,
        mime="image/jpeg",
        description_url="https://commons.wikimedia.org/wiki/File:Poster.jpg",
        license_class="attribution",
        license_name="CC BY 4.0",
        license_url="https://creativecommons.org/licenses/by/4.0/",
        author="Example Print Studio",
        attribution_required=True,
    )
    return replace(value, **changes)


def test_only_exact_commons_posters_with_explicit_compatible_rights_are_eligible() -> None:
    query = ShowPosterQuery("The Junipers", "2004-02-29", "Lantern Hall")
    correct = _poster()
    wrong = (
        _poster(title="File:Junipers Tribute - Lantern Hall - 2004-02-29 poster.jpg"),
        _poster(title="File:Junipers - Lantern Hall Annex - 2004-02-29 poster.jpg"),
        _poster(title="File:Junipers - Lantern Hall - 2004-02-28 poster.jpg"),
        _poster(title="File:Junipers - Lantern Hall - 2004-02-29 photo.jpg"),
        _poster(license_name=None),
        _poster(license_class="unknown", license_name="Unclear"),
        _poster(license_class="non_free", license_name="Fair use"),
        _poster(license_url="https://example.invalid/licenses/by/4.0/"),
        _poster(author=None),
        _poster(restrictions="permission required"),
        _poster(description_url="https://example.invalid/wiki/File:Poster.jpg"),
        _poster(image_url="https://example.invalid/wikipedia/commons/Poster.jpg"),
    )

    assert eligible_show_posters(query, [*wrong, correct], "free") == (correct,)
    assert eligible_show_posters(query, [correct], "public_domain") == ()


def test_poster_description_can_prove_the_exact_show_even_with_an_unclear_file_name() -> None:
    query = ShowPosterQuery("The Junipers", "2004-02-29", "Lantern Hall")
    supported = _poster(
        title="File:Poster scan.jpg",
        description="Concert poster for The Junipers at Lantern Hall on 29 February 2004.",
    )
    wrong_date = _poster(
        description="Concert poster for The Junipers at Lantern Hall on 21 February 2004.",
    )
    wrong_act = _poster(
        title="File:Generic poster.jpg",
        description="Concert poster for The Junipers Tribute at Lantern Hall on 29 February 2004.",
    )
    wrong_format = _poster(
        title="File:Junipers at Lantern Hall (2004-02-29).jpg",
        description="Photograph of The Junipers at Lantern Hall on 29 February 2004.",
    )

    assert eligible_show_posters(
        query, [wrong_date, wrong_act, wrong_format, supported], "free"
    ) == (supported,)


@pytest.mark.parametrize(
    "description",
    [
        "Poster for a Example Band concert at Example Hall, Example City, 8 May 1977",
        "Concert poster for Example Band at Example Hall, Example City, May 8, 1977.",
        "Digitised ephemera kept by the venue. Flyer, Example Band, Example Hall, 1977-05-08.",
    ],
)
def test_offline_commons_description_supports_a_show_without_a_title_template(
    description: str,
) -> None:
    query = ShowPosterQuery("Example Band", "1977-05-08", "Example Hall")
    supported = _poster(title="File:Scanned ephemera 82.jpg", description=description)

    assert eligible_show_posters(query, [supported], "free") == (supported,)


def test_other_full_dates_or_named_acts_make_the_poster_ambiguous() -> None:
    query = ShowPosterQuery("Example Band", "1977-05-08", "Example Hall")
    title = "File:Example Band - Example Hall - 1977-05-08 poster.jpg"
    other_date = _poster(title=title, description="Another show is listed for 18 May 1977.")
    other_act = _poster(title=title, description="The image also lists Former Act.")
    search_result = _poster(title="File:Former Act - Example Hall - 1977-05-08 poster.jpg")

    assert eligible_show_posters(query, [other_date, other_act, search_result], "free") == ()
