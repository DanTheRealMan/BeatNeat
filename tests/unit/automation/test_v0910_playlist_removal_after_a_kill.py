"""A removal or a restore of a song in a playlist is killed. The next start finishes it, and none of
its hidden files stays in the music folder (0.9.10)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.repair_bench import Stopped
from tests.unit.automation.test_v0798a_duplicate_user_data import _Library, make_library
from tests.unit.automation.test_v0910_restore_undo import _removed_ids
from tests.unit.automation.test_v092_interrupted_restores import _restores

from beatneat.application import removal_playlists
from beatneat.application.duplicate_recycle import DuplicateRecycleService, restore_staging
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore

_BOTH = b"#EXTM3U\nDevice Copies/iPod-1/High Hopes.mp3\n"


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Library]:
    for each in make_library(tmp_path, monkeypatch):
        (each.music / "Mix.m3u8").write_bytes(_BOTH)
        yield each


def _hidden(library: _Library) -> list[str]:
    return sorted(path.name for path in library.music.rglob(".*") if path.is_file())


def _killed_at_the_last_entry(patch: pytest.MonkeyPatch, *, written: bool) -> None:
    append = DuplicateRecoveryEventStore.append

    def ends(store: Any, **values: Any) -> Any:
        if values["event_type"] != "COMPLETED":
            return append(store, **values)
        if written:
            append(store, **values)
        raise Stopped

    patch.setattr(DuplicateRecoveryEventStore, "append", ends)


@pytest.mark.parametrize("written", [False, True], ids=["before", "after"])
def test_a_removal_killed_at_its_last_entry_leaves_no_playlist_copy(
    library: _Library, written: bool
) -> None:
    with pytest.MonkeyPatch.context() as patch:
        _killed_at_the_last_entry(patch, written=written)
        with pytest.raises(Stopped):
            library.remove()
    recover_media_transactions(library.service.session_factory)
    assert not library.removed.exists() and library.kept.exists()
    assert b"iPod-1" not in (library.music / "Mix.m3u8").read_bytes()
    assert not _hidden(library)


@pytest.mark.parametrize("written", [False, True], ids=["before", "after"])
def test_a_restore_killed_at_its_last_entry_leaves_no_playlist_copy(
    library: _Library, written: bool
) -> None:
    (removal,) = _removed_ids(library.remove())
    with pytest.MonkeyPatch.context() as patch:
        _killed_at_the_last_entry(patch, written=written)
        with pytest.raises(Stopped):
            library.service.restore_duplicate(removal)
    recover_media_transactions(library.service.session_factory)
    assert library.removed.exists() and library.kept.exists()
    assert (library.music / "Mix.m3u8").read_bytes() == _BOTH
    assert _restores(library.service)[-1].event_type == "COMPLETED"
    assert not _hidden(library)


@pytest.mark.parametrize("copied", [0, 100, None], ids=["empty", "half", "whole"])
def test_a_restore_killed_while_it_copies_the_song_leaves_no_copy(
    library: _Library, copied: int | None
) -> None:
    song = library.removed.read_bytes()
    (removal,) = _removed_ids(library.remove())
    after_removal = (library.music / "Mix.m3u8").read_bytes()

    def killed(_self: Any, receipt: Any, *, operation_id: str, **_options: Any) -> None:
        receipt.path.parent.mkdir(parents=True, exist_ok=True)
        restore_staging(receipt.path, operation_id).write_bytes(song[:copied])
        raise Stopped

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(DuplicateRecycleService, "restore", killed)
        with pytest.raises(Stopped):
            library.service.restore_duplicate(removal)
    assert any(name.endswith(".restore") for name in _hidden(library))
    recover_media_transactions(library.service.session_factory)
    assert not library.removed.exists() and not _hidden(library)
    assert (library.music / "Mix.m3u8").read_bytes() == after_removal
    # Nothing came back, so the song can be restored now.
    library.service.restore_duplicate(removal)
    assert library.removed.read_bytes() == song and not _hidden(library)
    assert (library.music / "Mix.m3u8").read_bytes() == _BOTH


def test_another_programs_hidden_file_stays(library: _Library) -> None:
    (removal,) = _removed_ids(library.remove())
    library.removed.parent.mkdir(parents=True, exist_ok=True)
    other = library.removed.with_name(".High Hopes.mp3.somebody.restore")
    other.write_bytes(b"not BeatNeat's")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(removal_playlists, "publish_removal_playlists", _stop)
        with pytest.raises(Stopped):
            library.service.restore_duplicate(removal)
    recover_media_transactions(library.service.session_factory)
    assert library.removed.exists() and _hidden(library) == [other.name]


def _stop(*_args: Any, **_options: Any) -> None:
    raise Stopped
