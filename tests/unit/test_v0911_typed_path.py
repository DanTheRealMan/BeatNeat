"""A path from the keyboard counts as whole on this computer, or as one of a Windows PC."""

from pathlib import PurePosixPath, PureWindowsPath

import pytest

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import typed_path as typed
from beatneat.ui.playlist_arrange_model import notice_words


@pytest.mark.parametrize("local", [PureWindowsPath, PurePosixPath])
@pytest.mark.parametrize(
    ("text", "whole"),
    [
        (r"C:\Lists\Drive.m3u8", (True, True)),
        (r" \\server\music\Drive.m3u8 ", (True, True)),
        ("/home/me/Lists/Drive.m3u8", (False, True)),
        ("Lists/Drive.m3u8", (False, False)),
        ("", (False, False)),
        ("  ", (False, False)),
    ],
)
def test_a_whole_path_is_known_on_every_system(monkeypatch, local, text, whole) -> None:
    monkeypatch.setattr(typed, "PurePath", local)
    path = typed.typed_path(text)
    assert (path is not None) == whole[local is PurePosixPath]
    if path is not None:
        assert str(path) == text.strip()


def test_a_full_disk_says_that_nothing_was_written_in_the_readers_language() -> None:
    notice = {"code": "refused", "reason": "The disk is full.", "help": "Nothing was written."}
    assert notice_words(notice) == ("The disk is full.", "Nothing was written.")
    with using_catalog(load_catalog("de")):
        assert notice_words(notice)[1] == "Es wurde nichts geschrieben."
