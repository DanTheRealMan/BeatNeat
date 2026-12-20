"""0.8.37 (part LE, AUTO-10): Activity says what a write replaced, old -> new.

A file write's ``PREPARED`` event carries the values it wrote (the manifest's ``managed_values``)
and, since 0.7.54, the tags the file had before (``tag_before_state``). A row's details compare
them per track; a write without a before-state (older, or ``journal_tag_before_state`` off) says
"tags written" as before. The real end-to-end Apply is in ``test_v08x_activity_feed.py``.
"""

from __future__ import annotations

import json
from typing import Any

from beatneat.application.activity_feed import (
    FieldChange,
    _file_track,
    field_changes,
)
from beatneat.db.activity_repository import FileWriteFacts


def _id3(text: str | list[str]) -> str:
    values = [text] if isinstance(text, str) else text
    return json.dumps({"text": values}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _payload(managed: dict[str, Any], items: list[list[Any]] | None, *, omitted: int = 0) -> str:
    payload: dict[str, Any] = {
        "manifest_document": json.dumps({"managed_values": managed, "decision_id": "d"}),
        "source": "M:\\Music\\Artist\\Album\\01 Title.mp3",
    }
    if items is not None:
        payload["tag_before_state"] = {
            "version": 1,
            "policy": 1,
            "tag_system": "id3",
            "snapshot_sha256": "0" * 64,
            "item_count": len(items) + omitted,
            "items": items,
            "omitted": omitted,
            "unreadable": [],
        }
    return json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


MANAGED = {
    "title": "Afterglow",
    "artist": "Neon Atlas",
    "album_artist": "Neon Atlas",
    "album": "Copper Fields",
    "track_number": 3,
    "track_total": 12,
    "disc_number": None,
    "disc_total": None,
    "date": "1991-10-25",
    "genre": "Synthpop",
    "composer": None,
}


def test_a_write_says_each_tag_it_changed_old_and_new() -> None:
    items = [
        ["ID3:TIT2", _id3("afterglow"), "title"],
        ["ID3:TPE1", _id3("Neon Atlas"), "artist"],
        ["ID3:TALB", _id3("Old Album"), "album"],
        ["ID3:TCON", _id3("Pop"), "genre"],
        ["ID3:TCOM", _id3("A. Writer"), "composer"],
        ["ID3:TRCK", _id3("3/12"), "track"],
        ["ID3:APIC", json.dumps({"sha256": "f" * 64, "size": 10}), "cover"],
    ]
    changes = field_changes(_payload(MANAGED, items))
    assert changes == (
        FieldChange("title", "Title", "afterglow", "Afterglow"),
        FieldChange("album", "Album", "Old Album", "Copper Fields"),
        # The file had no album artist and no date: a value where there was none.
        FieldChange("album_artist", "Album artist", None, "Neon Atlas"),
        FieldChange("date", "Date", None, "1991-10-25"),
        FieldChange("genre", "Genre", "Pop", "Synthpop"),
        # A tag the write removes.
        FieldChange("composer", "Composer", "A. Writer", None),
    )
    assert changes[0].text() == "Title: “afterglow” → “Afterglow”"
    assert changes[-1].text() == "Composer: “A. Writer” → none"


def test_a_cut_short_before_state_names_only_what_it_holds() -> None:
    items = [["ID3:TIT2", _id3("afterglow"), "title"]]
    changes = field_changes(_payload(MANAGED, items, omitted=4))
    # Fields the before-state left out are unknown: never "none -> value".
    assert [change.field for change in changes] == ["title"]


def test_no_before_state_or_an_unreadable_payload_has_no_changes() -> None:
    assert field_changes(_payload(MANAGED, None)) == ()
    assert field_changes("not json") == ()
    assert field_changes(json.dumps({"manifest_document": "{]"})) == ()
    unchanged = [
        ["ID3:TIT2", _id3("Afterglow"), "title"],
        ["ID3:TPE1", _id3("Neon Atlas"), "artist"],
    ]
    managed = {"title": "Afterglow", "artist": "Neon Atlas"}
    assert field_changes(_payload(managed, unchanged)) == ()


def test_several_genres_and_other_tag_systems_read_as_text() -> None:
    items = [
        ["ID3:TCON", _id3(["Rock", "Pop"]), "genre"],
        ["VORBIS:TITLE", json.dumps("old title"), "title"],
        ["MP4:\u00a9alb", json.dumps(["Old Album"]), "album"],
        ["ID3:COMM", json.dumps({"sha256": "a" * 64, "chars": 9000}), "composer"],
    ]
    managed = {
        "title": "New Title",
        "album": "Old Album",
        "genre": "Rock",
        "genres": ["Rock", "Pop Rock"],
        "composer": "Writer",
    }
    changes = {change.field: change for change in field_changes(_payload(managed, items))}
    assert changes["genre"] == FieldChange("genre", "Genre", "Rock; Pop", "Rock; Pop Rock")
    assert changes["title"].before == "old title"
    assert "album" not in changes
    # A long value the journal keeps only by its digest is no value to show.
    assert changes["composer"].before is None


def test_a_track_line_names_three_changes_and_counts_the_rest() -> None:
    fact = FileWriteFacts(
        operation_id="op",
        source="M:\\Music\\Artist\\Album\\01 Title.mp3",
        target="M:\\Music\\Artist\\Album\\01 Title.mp3",
        decision_id="d",
        title="Afterglow",
        artist="Neon Atlas",
        album="Copper Fields",
    )
    changes = tuple(FieldChange(f"f{index}", f"Field {index}", "a", "b") for index in range(5))
    track = _file_track(fact, undo=False, changes=changes)
    assert track.detail == ("Field 0: “a” → “b”; Field 1: “a” → “b”; Field 2: “a” → “b”; 2 more")
    assert track.changes == changes
    # Without changes (no before-state), the line is as before.
    assert _file_track(fact, undo=False).detail == "tags written (album Copper Fields)"
    assert _file_track(fact, undo=True, changes=changes).detail == "restored from its backup"
    long = FieldChange("title", "Title", "x" * 80, "y")
    assert long.text() == "Title: “" + "x" * 59 + "…” → “y”"
