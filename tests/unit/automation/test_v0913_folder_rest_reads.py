"""A Rename that has nothing to do with an Inbox folder reads its plan as often as before (0.9.13).

Every title, artist and folder here is invented."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from tests.naming_fixtures import YEAR_PATTERN, named_library

from beatneat.db.filename_rename_repository import FilenameRenameEventStore

OLD = "The Alders/Coastlines"


def _reads(folder: Path, monkeypatch: pytest.MonkeyPatch, playlists: int) -> tuple[int, int]:
    """How often one Rename and its Undo read the plan of the Rename."""

    loaded: Counter[str] = Counter()
    load = FilenameRenameEventStore.load_transaction

    def counted(self: FilenameRenameEventStore, operation_id: str) -> Any:
        loaded[operation_id] += 1
        return load(self, operation_id)

    with named_library(folder, naming_template=YEAR_PATTERN) as library:
        album = library.album(OLD, 2, year="1969")
        for number in range(playlists):
            (library.root / OLD / f"list {number}.m3u8").write_bytes(b"#EXTM3U\n# nothing yet\n")
        with monkeypatch.context() as patch:
            patch.setattr(FilenameRenameEventStore, "load_transaction", counted)
            renamed = library.rename(album)
            there = loaded.pop(renamed["operation_id"])
            assert renamed["moved_along"]["moved"] == playlists
            library.service.undo_filename_rename(renamed["operation_id"])
        assert len(list((library.root / OLD).glob("*.m3u8"))) == playlists
        return there, loaded[renamed["operation_id"]]


def test_more_playlists_do_not_read_the_plan_more_often(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("few", "many"):
        (tmp_path / name).mkdir()
    few = _reads(tmp_path / "few", monkeypatch, 1)
    assert _reads(tmp_path / "many", monkeypatch, 12) == few
