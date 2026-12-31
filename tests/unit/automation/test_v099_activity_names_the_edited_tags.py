"""0.9.9: Activity's details name the tags a tag edit wrote, and no others.

A tag edit's manifest names its fields in ``tag_patch``; its other values only label the file. They
were read as written, so a title edit also said "Album: "…" → none". Real edits of synthetic files,
and a row as BeatNeat 0.9.8 saved it."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TCOM, TCON, TDRC, TIT2, TPE1, TPE2
from sqlalchemy import select

from beatneat.application.activity_feed import field_changes
from beatneat.application.mutation_plan import managed_values_document
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.service import AutomationService
from beatneat.automation.tag_editor import TagEditorOperations, TagEditTrack
from beatneat.config import AppPaths
from beatneat.db.models import FileTransactionEventModel
from beatneat.domain.loudness import LoudnessTags
from beatneat.domain.musical_tag_values import MusicalTagValues

_TITLE = {"action": "case", "field": "title", "mode": "upper"}
_NO_ALBUM = {"action": "set", "field": "album", "value": None}


@pytest.fixture
def music(tmp_path: Path) -> Path:
    music = tmp_path / "music"
    music.mkdir()
    for index in range(3):
        path = music / f"clip{index}.mp3"
        path.write_bytes(mpeg_frames(layer=3))
        tag = ID3()
        for frame, text in (
            (TIT2, f"Title {index}"),
            (TPE1, ["One", "Two"]),
            (TPE2, "One"),
            (TALB, "Paper Harbor"),
            (TDRC, "1991"),
            (TCON, ["Rock", "Pop"]),
            (TCOM, "A. Writer"),
        ):
            tag.add(frame(encoding=3, text=[text] if isinstance(text, str) else text))
        tag.save(path)
    return music


@pytest.fixture
def service(tmp_path: Path, music: Path) -> Iterator[AutomationService]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    service.add_root(music)
    service.scan(roots=[music])
    service.update_settings(
        {"backup_directory": str(tmp_path / "recovery"), "tag_editor_enabled": True}
    )
    try:
        yield service
    finally:
        service.close()


def _payloads(service: AutomationService) -> list[str]:
    model = FileTransactionEventModel
    with service.session_factory() as session:
        rows = session.scalars(
            select(model.payload_document)
            .where(model.event_type == "PREPARED")
            .order_by(model.sequence)
        )
        return [str(row) for row in rows]


def _edit(
    service: AutomationService, music: Path, *actions: dict[str, Any], files: int = 1
) -> list[list[str]]:
    """Apply the actions, and what Activity's details then say of each file."""

    selected = [
        TagEditTrack.model_validate(
            {
                "inventory_id": service.get_inventory(path)["id"],
                "path": str(path),
                "actions": list(actions),
            }
        )
        for path in sorted(music.glob("*.mp3"))[:files]
    ]
    editor = TagEditorOperations(service)
    preview = editor.preview_tracks(selected, source="editor")
    assert editor.execute(preview["confirmation_id"], source="editor")["written"] == files
    return [[change.text() for change in field_changes(row)] for row in _payloads(service)]


def test_activity_page_still_matches_the_new_title_and_shows_it(service, music):
    from beatneat.application.activity_feed import read_activity, read_activity_detail

    _edit(service, music, {"action": "set", "field": "title", "value": "Beam at night"})
    for term in ("Beam at night", "Title 0", "Paper Harbor", "clip0.mp3"):
        hits = read_activity(
            service.session_factory, query=term, offset=0, activity_filter="file_changes"
        ).entries
        assert len(hits) == 1, term
        (entry,) = hits
        assert entry.matches(term)
        assert (
            "Beam at night" in read_activity_detail(service.session_factory, entry).tracks[0].title
        )


def test_a_title_edit_names_only_the_title(service, music):
    assert _edit(service, music, _TITLE) == [["Title: “Title 0” → “TITLE 0”"]]


def test_a_cleared_album_still_says_none(service, music):
    assert _edit(service, music, _NO_ALBUM) == [["Album: “Paper Harbor” → none"]]


def test_several_fields_are_each_named(service, music):
    assert _edit(
        service,
        music,
        _TITLE,
        {"action": "set", "field": "genre", "value": "Jazz"},
        {"action": "set", "field": "composer", "value": None},
        {"action": "set", "field": "bpm", "value": "120"},  # not among the fields compared
    ) == [
        [
            "Title: “Title 0” → “TITLE 0”",
            "Genre: “Rock; Pop” → “Jazz”",
            "Composer: “A. Writer” → none",
        ]
    ]


def test_an_edit_of_several_files_names_each_files_own_change(service, music):
    assert _edit(service, music, _TITLE, files=3) == [
        [f"Title: “Title {index}” → “TITLE {index}”"] for index in range(3)
    ]


@pytest.mark.parametrize(
    "written",
    [
        {"musical_tags": MusicalTagValues(bpm=120)},
        {"loudness_tags": LoudnessTags((("REPLAYGAIN_TRACK_GAIN", "-3.00 dB"),))},
        {"lyrics": "A made-up line"},
    ],
    ids=["tempo", "loudness", "lyrics"],
)
def test_a_tempo_loudness_or_lyrics_write_names_no_other_tag(written):
    label = ManagedID3Values("Title 0", "One", *(None,) * 8)
    managed = managed_values_document(replace(label, **written), 3)
    assert _changes(managed) == []


def _changes(managed: dict[str, Any], **manifest: Any) -> list[str]:
    before = [
        ["ID3:TIT2", json.dumps({"text": ["Title 0"]}), "title"],
        ["ID3:TPE1", json.dumps({"text": ["One", "Two"]}), "artist"],
        ["ID3:TALB", json.dumps({"text": ["Paper Harbor"]}), "album"],
    ]
    payload = {
        "manifest_document": json.dumps({**manifest, "managed_values": managed}),
        "tag_before_state": {"items": before, "omitted": 0},
    }
    return [change.text() for change in field_changes(json.dumps(payload))]


# A title edit as BeatNeat 0.9.8 saved it (its folders shortened).
_SAVED_BY_098 = """
{"manifest_document": "{\\"artwork_action\\":\\"preserve_existing\\",\\"managed_values\\":
{\\"album\\":null,\\"album_artist\\":null,\\"artist\\":\\"One; Two\\",\\"composer\\":null,
\\"date\\":null,\\"disc_number\\":null,\\"disc_total\\":null,\\"genre\\":null,\\"producer\\":null,
\\"publisher\\":null,\\"tag_patch\\":{\\"title\\":[\\"TITLE 0\\"]},\\"title\\":\\"Title 0\\",
\\"track_number\\":null,\\"track_total\\":null},\\"schema_version\\":4,
\\"target_relative_path\\":\\"clip0.mp3\\"}",
"source": "clip0.mp3",
"tag_before_state": {"item_count": 7, "items": [
["ID3:TCOM", "{\\"text\\":[\\"A. Writer\\"]}", "composer"],
["ID3:TIT2", "{\\"text\\":[\\"Title 0\\"]}", "title"],
["ID3:TPE1", "{\\"text\\":[\\"One\\",\\"Two\\"]}", "artist"],
["ID3:TALB", "{\\"text\\":[\\"Paper Harbor\\"]}", "album"],
["ID3:TDRC", "{\\"text\\":[\\"1991\\"]}", "date"],
["ID3:TCON", "{\\"text\\":[\\"Rock\\",\\"Pop\\"]}", "genre"],
["ID3:TPE2", "{\\"text\\":[\\"One\\"]}", "album_artist"]],
"omitted": 0, "policy": "tag-preservation-v1", "tag_system": "id3", "unreadable": [],
"version": "tag-before-state-v1"}}
""".replace("\n", "")


def test_a_title_edit_that_098_saved_names_only_the_title():
    changes = [change.text() for change in field_changes(_SAVED_BY_098)]
    assert changes == ["Title: “Title 0” → “TITLE 0”"]
