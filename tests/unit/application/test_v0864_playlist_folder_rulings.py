"""0.8.64: the coordinator's rulings on a folder the playlist search can't look in.

A folder that can't be searched must not block Apply or the other
playlists.

1. Between the confirmation and the write, only the problems that ask are compared; a library
   folder that appears or disappears is noted for History, never a refusal.
2. The search's limit of folder entries stays a notice, and says plainly that the search stopped
   early and what it didn't reach wasn't checked.
3. "Doesn't exist" (the folder is gone) and "isn't answering" (its drive or share didn't respond)
   are told apart; neither asks for a choice.
"""

from __future__ import annotations

import errno
from pathlib import Path

import pytest

from beatneat.application import playlist_file_updates as updates
from beatneat.application.playlist_file_updates import (
    ENTRY_LIMIT_REASON,
    GONE_FOLDER_REASON,
    UNAVAILABLE_LIBRARY_FOLDER_REASON,
    UNREADABLE_FOLDER_REASON,
    PlaylistProblem,
    folder_failure_reason,
    folder_problems_line,
    playlist_folder_line,
    search_stopped_early,
)
from beatneat.automation.apply_repairs import (
    RepairRefused,
    folder_change_words,
    require_same_playlist_problems,
)
from beatneat.ui.playlist_file_confirmation import playlist_exception_dialog_fields

_PLAYLIST = PlaylistProblem(Path("C:/Music/Broken.m3u8"), "The playlist is not valid UTF-8.")


def _folder(name: str, reason: str = UNAVAILABLE_LIBRARY_FOLDER_REASON) -> PlaylistProblem:
    return PlaylistProblem(Path("C:/Music") / name, reason, "folder")


# -- 1. the confirmation and the write ----------------------------------------------------------


def test_a_folder_that_appears_or_disappears_is_noted_never_refused() -> None:
    assert require_same_playlist_problems([_PLAYLIST], [_PLAYLIST]) == ""
    appeared = require_same_playlist_problems([_PLAYLIST], [_PLAYLIST, _folder("Old Rips")])
    assert appeared.startswith("Playlists: after the confirmation, 1 more library folder")
    assert "Old Rips" in appeared and "weren't checked" in appeared
    assert "C:/Music" not in appeared  # the folder's name, never its full path
    gone = require_same_playlist_problems([_folder("Old Rips"), _folder("Live")], [])
    assert gone == (
        "Playlists: 2 library folders the confirmation listed could be searched by the time of "
        "the write (library folder Old Rips: The drive or share that holds this folder isn't "
        "answering, so it wasn't searched for playlists; library folder Live: The drive or share "
        "that holds this folder isn't answering, so it wasn't searched for playlists)."
    )
    both = folder_change_words([_folder("A")], [_folder("B")])
    assert "1 more library folder" in both and "1 library folder the confirmation" in both


def test_a_playlist_problem_that_appears_or_disappears_still_refuses() -> None:
    with pytest.raises(RepairRefused, match="did not include"):
        require_same_playlist_problems([_folder("Old Rips")], [_folder("Old Rips"), _PLAYLIST])
    with pytest.raises(RepairRefused, match="no longer found"):
        require_same_playlist_problems([_PLAYLIST, _folder("Old Rips")], [])


# -- 2. the search's limit ----------------------------------------------------------------------


def test_the_entry_limit_says_the_search_stopped_early() -> None:
    stopped = _folder("Deep", ENTRY_LIMIT_REASON)
    line = folder_problems_line([stopped])
    assert line == (
        "The playlist search stopped early at its limit of 2,000,000 folder entries, so "
        "playlists in the folders it didn't reach weren't checked."
    )
    with_others = folder_problems_line([stopped, _folder("Old Rips")])
    assert with_others.startswith("The playlist search stopped early")
    assert with_others.endswith(
        "1 other library folder couldn't be searched for playlists, so any playlists there "
        "weren't checked."
    )
    assert playlist_folder_line(2, stopped_early=True).startswith("The playlist search stopped")
    assert folder_problems_line([_PLAYLIST]) == ""
    fields = playlist_exception_dialog_fields([stopped.display_document()])
    assert fields["required_acknowledgement"] == ""
    assert fields["details_problem"].startswith("The playlist search stopped early")
    assert search_stopped_early([stopped.display_document()])
    assert not search_stopped_early([_PLAYLIST.display_document()])


# -- 3. gone or not answering -------------------------------------------------------------------


def test_a_gone_folder_and_one_whose_share_isnt_answering_are_told_apart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gone = tmp_path / "Album"
    assert folder_failure_reason(gone, FileNotFoundError(errno.ENOENT, "gone")) == (
        GONE_FOLDER_REASON
    )
    assert "doesn't exist any more" in GONE_FOLDER_REASON
    network = OSError(errno.EIO, "The specified network name is no longer available")
    network.winerror = 64  # type: ignore[attr-defined]
    assert folder_failure_reason(gone, network) == UNAVAILABLE_LIBRARY_FOLDER_REASON
    assert "isn't answering" in UNAVAILABLE_LIBRARY_FOLDER_REASON
    assert folder_failure_reason(gone, PermissionError("denied")) == UNREADABLE_FOLDER_REASON
    # A "not found" with nothing above it answering is a share that is away, not a gone folder.
    monkeypatch.setattr(updates, "_parent_answers", lambda _path: False)
    assert folder_failure_reason(gone, FileNotFoundError(errno.ENOENT, "gone")) == (
        UNAVAILABLE_LIBRARY_FOLDER_REASON
    )
    for reason in (GONE_FOLDER_REASON, UNAVAILABLE_LIBRARY_FOLDER_REASON, ENTRY_LIMIT_REASON):
        assert not PlaylistProblem(gone, reason, "folder").needs_choice


def test_a_folder_that_vanishes_during_the_full_walk_is_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    from beatneat.domain.scope import ScanRoot

    library = tmp_path / "Library"
    album = library / "Artist" / "Album"
    album.mkdir(parents=True)
    (library / "Lists").mkdir()
    real = os.scandir

    def vanishing(path: str):  # type: ignore[no-untyped-def]
        if Path(path) == album:
            raise FileNotFoundError(errno.ENOENT, "gone", path)
        return real(path)

    monkeypatch.setattr(os, "scandir", vanishing)
    review = updates.plan_playlist_review((ScanRoot(library),), {album / "Old.mp3": None})
    assert [(problem.path, problem.reason) for problem in review.problems] == [
        (album, GONE_FOLDER_REASON)
    ]
    assert not updates.problems_needing_choice(review.problems)
