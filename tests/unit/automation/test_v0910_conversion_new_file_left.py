"""0.9.10: the new file of a conversion left its place before the Undo.

The Undo said "1 conversion undone." while the renamed new file stayed, so the song was there
twice. Now a change of BeatNeat is undone first, and else the answer says which file stays.
Synthetic songs only.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.lossless_conversion_support import write_wav
from tests.unit.automation.test_v0910_conversion_one_song_stays import Converted, seed

from beatneat.automation.service import AutomationService

assert seed  # the fixture: a synthetic library


@pytest.fixture(params=["format", "lossless"])
def converted(request: pytest.FixtureRequest, seed: Any) -> Iterator[Converted]:
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {
                "lossless_conversion_enabled": True,
                "lossless_conversion_replace_originals": True,
                "tag_editor_enabled": True,
                "path_update_mode": "standardized",
            }
        )
        yield Converted(service, seed.media_directory, request.param)


def _names(converted: Converted) -> list[str]:
    return sorted(path.name for path in converted.folder.rglob("*") if path.is_file())


def _alone(converted: Converted) -> Path:
    """One more song, converted. No playlist names it. Returns its new file."""

    song = converted.folder / "Four.wav"
    write_wav(song)
    converted.ids = converted.convert(song)
    return converted.folder / "Four.flac"


def _undo(converted: Converted) -> dict[str, Any]:
    name = "formats" if converted.kind == "format" else "lossless"
    arguments = {"operation_id": converted.ids[-1]}
    return dict(converted.service.invoke(f"library.convert_{name}.undo", arguments))


@pytest.mark.parametrize("tagged", [False, True], ids=["renamed", "renamed and tagged"])
def test_a_song_that_beatneat_renamed_is_named_and_nothing_changes(
    converted: Converted, tagged: bool
) -> None:
    """With a tag edit after the rename the original came back beside the renamed song."""

    service, flac = converted.service, converted.folder / "Three.flac"
    paths = {"paths": [str(flac)]}
    _edit(service, flac, "title", "Marble Kite")
    plan = service.invoke("library.rename.preview", paths)
    confirmed = {**paths, "confirmation_id": plan["confirmation_id"]}
    done = service.invoke("library.rename.execute", confirmed)
    (change,) = done["changes"]
    now = Path(change["target"])
    assert now.exists() and not flac.exists()
    if tagged:
        _edit(service, now, "genre", "Jazz")
    before = _names(converted)

    refused = converted.undo(2)

    assert refused == (
        f'Undo the newer change first: BeatNeat renamed "Three.flac". It is now "{now}". '
        "Nothing was changed."
    )
    assert _names(converted) == before


def _edit(service: AutomationService, path: Path, field: str, value: str) -> None:
    from beatneat.db.repositories import InventoryRepository

    with service.session_factory() as session:
        row = InventoryRepository(session).get_by_path(path)
        assert row is not None
        number = row.id
    action = {"action": "set", "field": field, "value": value}
    tracks = [{"inventory_id": number, "path": str(path), "actions": [action]}]
    plan = service.invoke("library.tags.preview", {"tracks": tracks})
    service.invoke("library.tags.apply", {"confirmation_id": plan["confirmation_id"]})


def test_a_file_that_another_program_renamed_is_named(converted: Converted) -> None:
    now = converted.folder / "Four (live).flac"
    _alone(converted).rename(now)

    answer = _undo(converted)

    assert "UNDONE" in {answer.get("state"), str(answer.get("outcome")).upper()}
    assert answer["new_file_missed"] is True
    if converted.kind == "format":
        assert answer["new_file"] == str(now) and str(now) in answer["new_file_note"]
        assert answer["new_file_note"] in answer["message"]
    else:
        assert "may be there under another name" in answer["new_file_note"]
    assert {"Four.wav", now.name} <= set(_names(converted))


def test_a_deleted_file_is_not_called_renamed(converted: Converted) -> None:
    _alone(converted).unlink()
    answer = _undo(converted)
    assert answer["new_file_missed"] is True and not answer.get("new_file")
    assert "may be there under another name" in answer["new_file_note"]
    assert "Four.wav" in _names(converted)


def test_a_new_file_that_goes_to_recovery_needs_no_word(converted: Converted) -> None:
    assert _alone(converted).exists()
    assert "new_file_missed" not in _undo(converted)
