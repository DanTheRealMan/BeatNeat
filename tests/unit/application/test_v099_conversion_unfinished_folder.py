"""0.9.9: BeatNeat ended while it took away an unfinished file of a conversion or a leveling.

On Linux and macOS such a file waits for its removal in a private folder beside it. The next start
finds that folder in the hidden folder of the conversion. Before, it could not move it, and the row
stayed at "needs recovery" at every start."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from tests.unit.application.test_v099_conversion_drive_away import (
    CONVERTED,
    Killed,
    Library,
    _stop_at,
    library,
)

from beatneat.application import format_conversion_transactions as conversions
from beatneat.application.recovery_retirement import PRIVATE_FOLDER

assert library  # the fixture: one song, converted under another name or the same one


def _ends_before_the_check(library: Library, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The conversion ends with its new file written and not noted; its hidden folder."""

    def ends() -> None:
        raise Killed

    with monkeypatch.context() as scoped:
        _stop_at(scoped, "noted", True, ends)
        with pytest.raises(Killed):
            library.convert()
    assert library.entry().state == "STARTED"
    (hidden,) = library.drive.glob(".convert-*")
    return hidden


@pytest.mark.parametrize("removed", [False, True], ids=["the file waits", "the file is gone"])
def test_a_start_settles_a_conversion_that_ended_while_it_took_its_own_file_away(
    library: Library, monkeypatch: pytest.MonkeyPatch, removed: bool
) -> None:
    hidden = _ends_before_the_check(library, monkeypatch)
    (stage,) = hidden.iterdir()
    private = hidden / f"{PRIVATE_FOLDER}{'0' * 32}"
    private.mkdir(mode=0o700)
    if removed:
        stage.unlink()
    else:
        stage.rename(private / stage.name)

    library.start()

    assert library.entry().state == "FAILED"
    assert library.is_original() and not hidden.exists()
    kept = [path.read_bytes() for path in library.root.rglob(f"*{stage.suffix}")]
    assert (CONVERTED in kept) is not removed


def test_a_start_that_ended_on_the_way_is_finished_by_the_next_one(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each start ends when the file is in the recovery folder and waits for its removal here."""

    hidden = _ends_before_the_check(library, monkeypatch)
    (stage,) = hidden.iterdir()

    def ends(path: Path, *_arguments: Any) -> bool:
        private = path.parent / f"{PRIVATE_FOLDER}{uuid4().hex}"
        private.mkdir(mode=0o700)
        path.rename(private / path.name)
        raise Killed

    with monkeypatch.context() as scoped:
        scoped.setattr(conversions, "remove_verified_file_by_handle", ends)
        for _start in range(2):
            with pytest.raises(Killed):
                library.start()
            assert not stage.exists() and library.entry().state == "STARTED"

    library.start()

    assert library.entry().state == "FAILED"
    assert library.is_original() and not hidden.exists()
    kept = [path.read_bytes() for path in library.root.rglob(f"*{stage.suffix}")]
    assert kept.count(CONVERTED) == 1


@pytest.mark.parametrize("lower", [False, True], ids=["beside them", "in the private folder"])
def test_nothing_moves_while_a_file_of_somebody_else_is_in_there(
    library: Library, monkeypatch: pytest.MonkeyPatch, lower: bool
) -> None:
    hidden = _ends_before_the_check(library, monkeypatch)
    (stage,) = hidden.iterdir()
    private = hidden / f"{PRIVATE_FOLDER}{'0' * 32}"
    private.mkdir(mode=0o700)
    stage.rename(private / stage.name)
    foreign = (private if lower else hidden) / "zz notes.txt"
    foreign.write_bytes(b"somebody else's")

    for _time in range(2):
        library.start()
        held = library.entry()
        assert held.state == "RECOVERY_REQUIRED"
        assert f'BeatNeat did not write "{foreign}", so it moved nothing there.' in held.message
        assert f'The original is at its place, "{library.source}".' in held.message
        assert foreign.read_bytes() == b"somebody else's"
        assert (private / stage.name).read_bytes() == CONVERTED

    foreign.unlink()
    library.start()
    assert library.entry().state == "FAILED"
    assert library.is_original() and not hidden.exists()


@pytest.mark.parametrize("there", [True, False], ids=["the original is there", "it is deleted"])
def test_undo_of_a_conversion_that_stopped_at_its_start_says_only_what_is_known(
    library: Library, monkeypatch: pytest.MonkeyPatch, there: bool
) -> None:
    """0.9.10: nothing was put in place, so nobody looked whether the original still is there."""

    hidden = _ends_before_the_check(library, monkeypatch)
    entry = library.entry()
    said = conversions.what_it_says(entry)
    assert said == f'Not finished. BeatNeat did not change the original, "{library.source}".'
    foreign = hidden / "zz notes.txt"
    foreign.write_bytes(b"somebody else's")
    library.start()
    assert library.entry().state == "RECOVERY_REQUIRED"
    foreign.unlink()
    if not there:
        library.source.unlink()

    undone = library.journaled.undo(entry.entry_id)

    assert (undone.state, library.source.exists()) == ("FAILED", there)
    for words in (undone.message, conversions.taken_back(undone)):
        assert words == "BeatNeat did not change the original."


def test_the_tagged_file_of_a_leveling_goes_as_well(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Killed right after the file without its tags went to the private folder."""

    hidden = _ends_before_the_check(library, monkeypatch)
    (stage,) = hidden.iterdir()
    private = hidden / f"{PRIVATE_FOLDER}{'0' * 32}"
    private.mkdir(mode=0o700)
    stage.rename(private / stage.name)
    (hidden / f"leveling-tags{stage.suffix}").write_bytes(b"with its tags")
    (hidden / ".companion-0").write_bytes(b"words")

    library.start()

    assert library.entry().state == "FAILED"
    assert library.is_original() and not hidden.exists()
    kept = {path.read_bytes() for path in library.root.rglob("*") if path.is_file()}
    assert {CONVERTED, b"with its tags", b"words"} <= kept
