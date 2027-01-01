"""0.9.12: another program renamed or deleted a file that the Undo of a lossless conversion needs.

The Undo names the file and where it was, and goes through once it can. The playlist names only
files that exist. Synthetic songs only.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.automation.test_v0910_conversion_one_song_stays import (
    BEFORE,
    Converted,
    Crash,
    converted,
    seed,
)

from beatneat.application import duplicate_recycle as recycle
from beatneat.application import lossless_conversion as lossless
from beatneat.db.lossless_conversion_repository import LosslessConversionEventStore

assert converted and seed  # the fixtures: three songs of one playlist, converted in one run
pytestmark = pytest.mark.parametrize("converted", ["lossless"], indirect=True)

THREE_IS_BACK = BEFORE.replace(b".wav", b".flac").replace(b"Three.flac", b"Three.wav")


def _names_only_files_that_exist(converted: Converted) -> None:
    lines = converted.playlist.read_text("utf-8-sig").splitlines()
    assert [
        line for line in lines if line[:1] != "#" and not (converted.folder / line).exists()
    ] == []


def _original(converted: Converted) -> Path:
    """The recovery copy of the third song's original."""

    events = LosslessConversionEventStore(converted.service.session_factory).events(
        converted.ids[2]
    )
    (path,) = (
        Path(str(event.details["recovery_path"]))
        for event in events
        if event.event_type == "ORIGINAL_RECOVERED"
    )
    return path


@pytest.mark.parametrize("deleted", [False, True])
def test_the_undo_names_the_flac_and_where_it_was(converted: Converted, deleted: bool) -> None:
    flac = converted.folder / "Three.flac"
    if deleted:
        flac.unlink()
    else:
        flac.rename(converted.folder / "Elsewhere.flac")
    answer = converted.service.invoke(
        "library.convert_lossless.undo", {"operation_id": converted.ids[2]}
    )
    assert answer["new_file_note"] == (
        f'"{flac}" was not there any more, so the FLAC may be there under another name.'
    )
    assert converted.playlist.read_bytes() == THREE_IS_BACK
    _names_only_files_that_exist(converted)


def test_a_missing_original_is_named_and_the_undo_waits_for_it(converted: Converted) -> None:
    copy = _original(converted)
    away = copy.with_name("Elsewhere.wav")
    copy.rename(away)
    before = converted.playlist.read_bytes()

    refused = converted.undo(2)

    assert refused == (
        f'Undo refused. "{copy}" is missing. It is the original of "Three.flac". '
        "Put it back there, then undo again. Nothing changed."
    )
    assert converted.playlist.read_bytes() == before and not converted.songs[2].exists()
    _names_only_files_that_exist(converted)

    away.rename(copy)
    assert converted.undo(2) == ""
    assert converted.songs[2].read_bytes() == converted.audio[2]
    assert converted.playlist.read_bytes() == THREE_IS_BACK


@pytest.mark.parametrize("crashed", [False, True])
def test_a_flac_renamed_after_an_undo_that_stopped_does_not_strand_the_original(
    converted: Converted, monkeypatch: pytest.MonkeyPatch, crashed: bool
) -> None:
    """Before, each later try wanted the FLAC's recovery copy, which there never was."""

    def stop(*_: object, **__: object) -> None:
        raise Crash if crashed else OSError(28, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(lossless, "_restore_from_recovery", stop)
        if crashed:
            with pytest.raises(Crash):
                converted.undo(2)
        else:
            assert converted.undo(2)
    flac = converted.folder / "Three.flac"
    flac.rename(converted.folder / "Elsewhere.flac")
    if crashed:
        converted.start()

    assert converted.undo(2) == ""

    assert converted.songs[2].read_bytes() == converted.audio[2]
    assert converted.playlist.read_bytes() == THREE_IS_BACK
    assert not converted.copies()
    _names_only_files_that_exist(converted)


@pytest.mark.parametrize("crashed", [False, True])
def test_a_flac_that_could_not_be_copied_once_does_not_end_the_undo_for_good(
    converted: Converted, monkeypatch: pytest.MonkeyPatch, crashed: bool
) -> None:
    """The copy's folder was there from the first try, so each later try was refused."""

    def stop(*_: object, **__: object) -> None:
        raise Crash if crashed else OSError(28, "No space left on device")

    flac = converted.folder / "Three.flac"
    song = flac.read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(recycle, "_copy_verified", stop)
        if crashed:
            with pytest.raises(Crash):
                converted.undo(2)
        else:
            assert "No space left on device" in converted.undo(2)
    assert flac.read_bytes() == song
    _names_only_files_that_exist(converted)
    if crashed:
        converted.start()

    assert converted.undo(2) == ""

    assert converted.songs[2].read_bytes() == converted.audio[2] and not flac.exists()
    assert converted.playlist.read_bytes() == THREE_IS_BACK
    _names_only_files_that_exist(converted)


@pytest.mark.parametrize("own", [True, False])
def test_an_undo_that_ended_in_the_middle_of_the_copy_goes_on(
    converted: Converted, monkeypatch: pytest.MonkeyPatch, own: bool
) -> None:
    """Half of BeatNeat's own copy makes way for a whole one. Any other file stays."""

    copies: list[Path] = []

    def half(source: Path, destination: Path, **_: object) -> None:
        destination.write_bytes(source.read_bytes()[:900] if own else b"Another file")
        copies.append(destination)
        raise Crash

    flac = converted.folder / "Three.flac"
    song = flac.read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(recycle, "_copy_verified", half)
        with pytest.raises(Crash):
            converted.undo(2)
    converted.start()
    said = converted.undo(2)

    (copy,) = copies
    assert converted.songs[2].read_bytes() == converted.audio[2]
    _names_only_files_that_exist(converted)
    if own:
        assert said == "" and copy.read_bytes() == song and not flac.exists()
        assert converted.playlist.read_bytes() == THREE_IS_BACK
    else:
        assert "recovery file changed" in said and flac.read_bytes() == song
        assert copy.read_bytes() == b"Another file"
