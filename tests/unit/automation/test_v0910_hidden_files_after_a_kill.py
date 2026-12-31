"""A kill can come while a repair or its Undo makes a hidden file beside the song. The next start
knows that file from the journal, and it doesn't stay in the music folder (0.9.10)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application import test_pending_file_recovery as tags
from tests.unit.automation import audio_trim_support, repair_bench
from tests.unit.automation.repair_bench import Stopped
from tests.unit.automation.test_v092_repair_publication import _posix

from beatneat.application.file_recovery import recover_file_transactions
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation import recovery_transaction as recovery

fingerprints = audio_trim_support.fingerprints


def _killed_while_copying(patch: pytest.MonkeyPatch) -> None:
    """The copy has begun, and the program ends: no cleanup of its own runs."""

    def begun(source: Path, target: Path) -> str:
        target.write_bytes(source.read_bytes()[:100])
        raise Stopped

    patch.setattr(recovery, "_copy_verified", begun)
    patch.setattr(recovery, "_drop_unfinished", lambda path, sha256: None)


def _killed_at_the_link_check(patch: pytest.MonkeyPatch) -> None:
    """The drive was asked for hard links, and the program ends before the second name goes."""

    def ends(path: Any, *args: Any, **kwargs: Any) -> None:
        raise Stopped

    patch.setattr(_posix(patch), "unlink", ends, raising=False)


@pytest.mark.parametrize("kind", repair_bench.KINDS)
def test_an_undo_killed_while_it_copies_leaves_no_half_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    with repair_bench.opened(kind, tmp_path, monkeypatch) as bench:
        before = bench.files()
        bench.repair()
        with monkeypatch.context() as patch:
            _killed_while_copying(patch)
            with pytest.raises(Stopped):
                bench.undo()
        assert len(bench.files()) == len(before) + 1  # the half copy
        recover_media_transactions(bench.service.session_factory)
        assert bench.song.read_bytes() == bench.original
        assert bench.files() == before


@pytest.mark.parametrize("undo", [False, True], ids=["repair", "undo"])
@pytest.mark.parametrize("kind", repair_bench.KINDS)
def test_a_kill_at_the_link_check_leaves_no_second_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, undo: bool
) -> None:
    with repair_bench.opened(kind, tmp_path, monkeypatch) as bench:
        before = bench.files()
        if undo:
            bench.repair()
        with monkeypatch.context() as patch:
            _killed_at_the_link_check(patch)
            with pytest.raises(Stopped):
                bench.undo() if undo else bench.repair()
        assert len(bench.files()) == len(before) + 2  # the hidden file and its second name
        recover_media_transactions(bench.service.session_factory)
        assert bench.song.read_bytes() == bench.original
        assert bench.files() == before
        assert os.stat(bench.song).st_nlink == 1


@pytest.mark.skipif(sys.platform not in {"linux", "win32"}, reason="verified file retirement")
def test_an_undo_of_tags_killed_between_the_two_names_of_its_copy_leaves_neither(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Where a copy gets its name by a hard link, it has two names for a moment."""

    store, event, song = tags._cut(tmp_path, monkeypatch, undo=True)
    written = song.read_bytes()
    staged = Path(event.payload["staged"])
    staged.write_bytes(Path(event.payload["backup"]).read_bytes())
    first = staged.with_name(f".{staged.name}.{'a' * 32}.tmp")
    os.link(staged, first)
    recover_file_transactions(store)
    assert store.load_transaction(event.operation_id)[-1].event_type == "RECOVERED_NOT_PROMOTED"
    assert not staged.exists() and not first.exists()
    assert song.read_bytes() == written
