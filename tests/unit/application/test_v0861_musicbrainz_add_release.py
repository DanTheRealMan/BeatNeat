"""0.8.61: an album research found nothing for seeds MusicBrainz's Add Release form.

The fields are MusicBrainz's documented release-editor seeding fields (wiki: Development/Seeding/
Release Editor). The page shows exactly what will be sent and posts it only when the person presses
its button; it has no script and handles no credentials. Synthetic albums only.
"""

from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path

import pytest

from beatneat.application.musicbrainz_add_release import (
    ADD_RELEASE_URL,
    DEFAULT_MEDIUM_FORMAT,
    NOTES,
    ReleaseSeed,
    SeedTrack,
    add_release_refusal,
    credit_names,
    date_parts,
    seed_fields,
    seed_page,
    tracks_in_order,
    write_seed_page,
)


def _album(**changes: object) -> ReleaseSeed:
    values: dict[str, object] = {
        "title": "Harbour  Lights",
        "artist": "The Example Band",
        "tracks": (
            SeedTrack("Low Tide", disc=1, number="1", length_seconds=201.4),
            SeedTrack("Night Ferry", disc=1, number="2", length_seconds=187.0),
            SeedTrack(
                "Lighthouse",
                disc=2,
                number="1",
                artist="The Example Band & Guest Singer",
                length_seconds=243.6,
            ),
        ),
        "date": "1999-04-07",
        "label": "Example Records",
        "catalog_number": "EX 042",
        "barcode": "0123456789012",
    }
    values.update(changes)
    return ReleaseSeed(**values)  # type: ignore[arg-type]


def test_the_fields_follow_musicbrainz_seeding_names_and_order() -> None:
    fields = seed_fields(_album())
    as_dict = dict(fields)
    assert fields[0] == ("name", "Harbour Lights")  # spaces folded
    assert [value for name, value in fields if name == "type"] == ["Album"]
    assert as_dict["status"] == "official"
    assert as_dict["artist_credit.names.0.name"] == "The Example Band"
    assert as_dict["artist_credit.names.0.artist.name"] == "The Example Band"
    assert (as_dict["events.0.date.year"], as_dict["events.0.date.month"]) == ("1999", "4")
    assert as_dict["events.0.date.day"] == "7"
    assert as_dict["labels.0.name"] == "Example Records"
    assert as_dict["labels.0.catalog_number"] == "EX 042"
    assert as_dict["barcode"] == "0123456789012"
    # Discs become mediums; lengths are whole milliseconds.
    assert as_dict["mediums.0.format"] == DEFAULT_MEDIUM_FORMAT
    assert as_dict["mediums.0.track.0.name"] == "Low Tide"
    assert as_dict["mediums.0.track.0.number"] == "1"
    assert as_dict["mediums.0.track.0.length"] == "201400"
    assert as_dict["mediums.0.track.1.length"] == "187000"
    assert as_dict["mediums.1.track.0.name"] == "Lighthouse"
    # Only a track credited differently from the album gets its own artist credit.
    assert "mediums.0.track.0.artist_credit.names.0.name" not in as_dict
    assert (
        as_dict["mediums.1.track.0.artist_credit.names.0.name"] == "The Example Band & Guest Singer"
    )
    assert fields[-1][0] == "edit_note" and "BeatNeat" in fields[-1][1]


def test_unknown_values_are_left_for_the_website() -> None:
    album = _album(date="", label="", catalog_number="", barcode="12 34", artist="")
    names = {name for name, _value in seed_fields(album)}
    assert not {name for name in names if name.startswith(("events.", "labels.", "artist_credit"))}
    assert "barcode" not in names  # not a valid barcode: never seeded
    partial = dict(seed_fields(_album(date="2004")))
    assert partial["events.0.date.year"] == "2004" and "events.0.date.month" not in partial
    track = dict(seed_fields(_album(tracks=(SeedTrack("", number=""),))))
    assert track["mediums.0.track.0.name"] == "Track 1"
    assert track["mediums.0.track.0.number"] == "1"
    assert "mediums.0.track.0.length" not in track


def test_types_and_statuses_are_the_websites_own_names() -> None:
    fields = seed_fields(_album(primary_type="EP", secondary_types=("Live",), status="bootleg"))
    assert [value for name, value in fields if name == "type"] == ["EP", "Live"]
    assert dict(fields)["status"] == "bootleg"
    for bad in ({"primary_type": "LP"}, {"secondary_types": ("Live bootleg",)}, {"status": "x"}):
        with pytest.raises(ValueError):
            seed_fields(_album(**bad))
    with pytest.raises(ValueError, match="title"):
        seed_fields(_album(title="  "))
    with pytest.raises(ValueError, match="tracks"):
        seed_fields(_album(tracks=()))


class _Form(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.forms: list[dict[str, str]] = []
        self.hidden: list[tuple[str, str]] = []
        self.scripts = 0
        self.external: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key: value or "" for key, value in attrs}
        if tag == "form":
            self.forms.append(values)
        elif tag == "input" and values.get("type") == "hidden":
            self.hidden.append((values["name"], values["value"]))
        elif tag == "script":
            self.scripts += 1
        if tag in {"link", "img", "iframe"} or (tag == "script" and "src" in values):
            self.external.append(tag)


def test_the_page_posts_exactly_the_shown_fields_only_when_pressed() -> None:
    album = _album(title='Quotes "and" <tags> & more')
    page = seed_page(album)
    parser = _Form()
    parser.feed(page)
    assert parser.forms == [
        {"method": "post", "action": ADD_RELEASE_URL, "accept-charset": "utf-8"}
    ]
    assert parser.hidden == seed_fields(album)  # escaped in the page, exact after parsing
    assert parser.scripts == 0 and parser.external == []  # nothing runs or loads by itself
    assert "Continue to MusicBrainz" in page
    assert "<tags>" not in page and "&lt;tags&gt;" in page
    assert "password" not in page.casefold()


def test_the_page_is_written_where_asked_with_a_safe_name(tmp_path: Path) -> None:
    path = write_seed_page(_album(), tmp_path / "pages", stem='Harbour/Lights: "1999"')
    assert path.parent == tmp_path / "pages" and path.suffix == ".html"
    assert "/" not in path.stem and ":" not in path.stem and '"' not in path.stem
    assert "Continue to MusicBrainz" in path.read_text("utf-8")


def test_a_long_or_unreadable_title_gets_a_short_name_of_its_own(tmp_path: Path) -> None:
    folder = tmp_path / "pages"
    long = write_seed_page(_album(), folder, stem="add-release-" + "Very Long Title " * 40, key="a")
    assert len(long.name) <= 80 + 1 + 10 + len(".html")  # readable part, dash, hash, suffix
    # Titles these names can't keep read alike, but each album keeps a page of its own.
    first = write_seed_page(_album(), folder, stem="add-release-海の灯", key="one")
    second = write_seed_page(_album(), folder, stem="add-release-山の光", key="two")
    assert first != second and first.name.startswith("add-release-")
    # The same album's page is written over rather than piling up.
    again = write_seed_page(_album(), folder, stem="add-release-海の灯", key="one")
    assert again == first and len(list(folder.iterdir())) == 3


def test_a_date_seeds_its_month_and_day_only_when_they_are_real() -> None:
    assert date_parts("1999-04-07") == (1999, 4, 7)
    assert date_parts("1999-04") == (1999, 4)
    assert date_parts("2004") == (2004,)
    assert date_parts("2001-13-45") == (2001,)
    assert date_parts("2001-02-30") == (2001,)
    assert date_parts("2001-13") == (2001,)
    assert date_parts("0000-01-01") == () and date_parts("unknown") == ()
    fields = dict(seed_fields(_album(date="2001-13-45")))
    assert fields["events.0.date.year"] == "2001"
    assert "events.0.date.month" not in fields and "events.0.date.day" not in fields


def test_a_featured_credit_is_seeded_as_two_artists_with_its_join_phrase() -> None:
    assert credit_names("Artist A feat. Artist B") == (("Artist A", " feat. "), ("Artist B", ""))
    assert credit_names("Artist A (ft. Artist B)") == (("Artist A", " (ft. "), ("Artist B", ")"))
    # A joint credit names one act, and "with" may be a band's own name.
    assert credit_names("North & South") == (("North & South", ""),)
    assert credit_names("Artist A with Artist B") == (("Artist A with Artist B", ""),)
    fields = dict(
        seed_fields(
            _album(
                artist="Artist A feat. Artist B",
                tracks=(SeedTrack("Duet", artist="Artist C (featuring Artist D)"),),
            )
        )
    )
    assert fields["artist_credit.names.0.name"] == "Artist A"
    assert fields["artist_credit.names.0.artist.name"] == "Artist A"
    assert fields["artist_credit.names.0.join_phrase"] == " feat. "
    assert fields["artist_credit.names.1.name"] == "Artist B"
    assert "artist_credit.names.1.join_phrase" not in fields
    track = "mediums.0.track.0.artist_credit.names"
    assert (fields[f"{track}.0.name"], fields[f"{track}.0.join_phrase"]) == (
        "Artist C",
        " (featuring ",
    )
    assert (fields[f"{track}.1.name"], fields[f"{track}.1.join_phrase"]) == ("Artist D", ")")


def test_control_characters_and_lone_surrogates_never_reach_the_page(tmp_path: Path) -> None:
    album = _album(
        title="Harbour\x00Lights\x07",
        tracks=(SeedTrack("Low\ud800 Tide\x1b", artist="Guest\x85Singer"),),
        label="Example\x7fRecords",
    )
    fields = seed_fields(album)
    values = "".join(name + value for name, value in fields)
    assert not any(ord(char) < 32 or 0x7F <= ord(char) <= 0x9F for char in values)
    assert not any(0xD800 <= ord(char) <= 0xDFFF for char in values)
    assert dict(fields)["name"] == "Harbour Lights"
    assert dict(fields)["mediums.0.track.0.name"] == "Low Tide"
    page = write_seed_page(album, tmp_path, stem="add-release-damaged", key="k")
    text = page.read_text("utf-8")
    assert "\x00" not in text and "Harbour Lights" in text


def test_the_page_says_research_found_nothing_and_how_the_release_is_seeded() -> None:
    page = seed_page(_album(notes=NOTES))
    assert "Research found no MusicBrainz release for this album." in page
    assert "MusicBrainz doesn't know" not in page
    assert "seeded as an official album" in page and "bootleg" in page


def test_only_an_album_research_found_nothing_for_is_offered() -> None:
    assert add_release_refusal(3, known=0, unresolved=3) == ""
    assert "already identifies 1 of the album's 3 tracks" in add_release_refusal(
        3, known=1, unresolved=2
    )
    # Research hasn't looked (not started, queued) or hasn't finished (failed, blocked).
    never = add_release_refusal(3, known=0, unresolved=0)
    assert never.startswith("Identify this album first") and "hasn't looked" in never
    partly = add_release_refusal(3, known=0, unresolved=2)
    assert partly.startswith("Identify this album first") and "1 of its 3 tracks" in partly
    assert add_release_refusal(0, known=0, unresolved=0) != ""


def test_tracks_are_ordered_by_disc_then_number() -> None:
    tracks = (
        SeedTrack("C", disc=2, number="1"),
        SeedTrack("B", disc=1, number="10"),
        SeedTrack("A", disc=1, number="2/12"),
        SeedTrack("Z", disc=0, number=""),
    )
    assert [track.title for track in tracks_in_order(tracks)] == ["A", "B", "Z", "C"]
