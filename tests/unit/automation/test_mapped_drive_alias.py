"""Artwork cohorts report resolved UNC paths; Plex sync needs the inventory's drive spelling."""

from pathlib import PureWindowsPath

import pytest

from beatneat.automation import service


@pytest.fixture
def mapped_y(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "_mapped_drive_roots", lambda: (("\\\\nas\\media\\", "M:\\"),))


def test_unc_path_under_a_mapped_share_uses_the_drive_letter(mapped_y) -> None:
    unc = PureWindowsPath(r"\\NAS\Media\Music\Main Library\The Kinks\Track.mp3")
    assert str(service._mapped_drive_alias(unc)) == r"M:\Music\Main Library\The Kinks\Track.mp3"


@pytest.mark.parametrize(
    "path", [r"C:\Temp\Track.mp3", r"M:\Music\Track.mp3", r"\\other\share\Track.mp3"]
)
def test_other_paths_are_unchanged(mapped_y, path) -> None:
    assert service._mapped_drive_alias(PureWindowsPath(path)) == PureWindowsPath(path)
