from pathlib import Path
from shutil import copyfile

import pytest
from tests.unit.application.test_v099_conversion_drive_away import (
    ENTRY,
    Library,
    RecoveryMemo,
    _fail,
    _stuck,
    conversions,
)
from tests.unit.application.test_v099_conversion_drive_away import library as library


def test_a_link_in_place_of_the_private_folder_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = conversions._Paths.build(
        tmp_path / "Song.wav",
        tmp_path / "Song.flac",
        root=tmp_path,
        entry=ENTRY,
        retire_source=True,
    )
    folder = paths.stage.parent
    folder.mkdir()

    def refuse(path: Path) -> None:
        raise conversions.MetadataMutationError("Link in path.")

    monkeypatch.setattr(conversions, "_assert_no_reparse_components", refuse)
    with pytest.raises((ValueError, conversions.MetadataMutationError)) as stopped:
        conversions._set_unfinished_aside(paths, ENTRY)
    assert str(folder) in str(stopped.value)
    assert folder.exists()


def test_a_manual_copy_is_reported_without_claiming_ownership(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stuck(library, monkeypatch)
    (hidden,) = library.drive.glob(".convert-*/*.flac")
    copyfile(hidden, library.target)
    library.start()
    entry = library.entry()
    assert "needs recovery" not in entry.message
    assert str(library.target) in entry.message
    assert hidden.read_bytes() == library.target.read_bytes()


def test_a_failed_undo_with_the_output_still_there_never_scans_the_library(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    library.convert()
    with monkeypatch.context() as scoped:
        _fail(scoped, "_copy_from_stable_handle", lambda path: path.parent == library.drive, 28)
        assert library.journaled.undo(ENTRY).state == "UNDO_FAILED"
    monkeypatch.setattr(conversions, "found_since", lambda *_: pytest.fail("inventory search"))
    library.start(RecoveryMemo(library.root / "judged.json"))
    assert library.is_converted()
