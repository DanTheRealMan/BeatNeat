"""0.8.60: a re-audit removal in two parts whose swaps both edit one local playlist file.

0.8.59 removes the swapped-out copies in two parts: with the metadata carry for copies restored
from the recovery folder, and without it for backup originals (their tags are researched after
the restore). 0.8.60 makes each part check the local playlist edits of its own swaps, planned
after the restores and after the part before it wrote its edits.

A synthetic library (real MPEG frames, temporary folders, no network):

* "Roam": the 192 kbps copy was removed for a clean 128 kbps copy; its recovery copy is there.
* "Greenfields": the same, but the recovery copy was cleared since and the backup drive holds
  the 192 kbps original with its older tags.
* One playlist lists both 128 kbps copies.

Found by these tests: each part's plan read a restored copy's audio from where it came from,
and a recovery copy is gone once it is restored (a backup original's stand-in was never there),
so the preview failed and the execute stopped after the restores. Now:

* both parts remove their copy and both playlist lines point at the restored copies; Undo puts
  every copy and the playlist back byte for byte;
* a second part whose playlist plan is refused keeps both of its copies and its playlist line,
  and the run still reports both parts.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0761_duplicate_copies import _integrity, _mp3
from tests.unit.automation.test_v0836dq_reaudit import _greenfields, _remove, _today, _truncated
from tests.unit.automation.test_v0859_reaudit_backup_copies import (
    mirrored,  # noqa: F401 - the shared fixture
)
from tests.unit.automation.test_v0859_reaudit_backup_originals import (
    Mirrored,
    _approve_all,
    _execute,
    _original,
    _preview,
)

from beatneat.automation.duplicate_reaudit import DuplicateReaudit

type Library = tuple[Path, Path, Path, Path, Path, bytes]


def _line(music: Path, path: Path) -> bytes:
    return path.relative_to(music).as_posix().encode()


def _two_swaps(library: Mirrored) -> Library:
    """Both 192 kbps copies removed by 0.8.35's ranking, Greenfields' recovery copy cleared
    since (the backup drive has its original), and a playlist of both kept copies."""

    service, music, drive, _share = library
    roam_better = _truncated(
        _mp3(music / "Assorted" / "Mix Tape" / "B-52s - Roam.mp3", title="Roam", kbps=192)
    )
    roam_worse = _mp3(
        music / "Main Library" / "B-52s" / "Cosmic Thing" / "04 Roam.mp3",
        title="Roam",
        kbps=128,
        marker=b"R128",
    )
    green_better, green_worse = _greenfields(service, music)  # scans the whole library
    service.fingerprint([roam_better, roam_worse])
    _integrity(service, roam_better, "fail", "truncated_final_frame")
    _integrity(service, roam_worse, "pass", "none")
    _remove(service, [roam_better, roam_worse])
    green_removal = _remove(service, [green_better, green_worse])
    assert not roam_better.exists() and not green_better.exists()
    (removed,) = green_removal["groups"][0]["removed"]
    shutil.rmtree(Path(removed["recovery_path"]).parent)
    _original(drive, music, green_better)
    _today(service)

    playlist = music / "Evening.m3u8"
    before = (
        b"#EXTM3U\r\n"
        + _line(music, roam_worse)
        + b"\r\nOutro.mp3\r\n"
        + _line(music, green_worse)
        + b"\r\n"
    )
    playlist.write_bytes(before)
    return roam_better, roam_worse, green_better, green_worse, playlist, before


def _approved(mirrored_library: Mirrored, library: Library) -> dict[str, Any]:
    service, music, _drive, _share = mirrored_library
    roam_better, _roam_worse, green_better, _green_worse, _playlist, _before = library
    preview = _preview(service)
    assert preview["by_verdict"] == {"swap": 2}, preview
    assert preview["files_from_backup_originals"] == 1
    (edit,) = preview["playlist_edits"]
    assert sorted(entry["after"].encode() for entry in edit["entries"]) == sorted(
        [_line(music, roam_better), _line(music, green_better)]
    )
    return _approve_all(service)


def _parts(done: dict[str, Any]) -> list[dict[str, Any]]:
    parts = list(done["duplicates_removal"]["parts"])
    assert len(parts) == 2, done["duplicates_removal"]
    return parts


def test_both_parts_edit_one_playlist_file_and_undo_restores_it(
    mirrored: Mirrored,  # noqa: F811
) -> None:
    service, music, _drive, _share = mirrored
    library = _two_swaps(mirrored)
    roam_better, roam_worse, green_better, green_worse, playlist, before = library

    done = _execute(service, _approved(mirrored, library))

    assert done["files_restored"] == 2 and done["files_removed"] == 2, done
    first, second = _parts(done)
    assert first["status"] == second["status"] == "completed", done["duplicates_removal"]
    assert second["metadata_carry"].startswith("off")
    assert roam_better.is_file() and green_better.is_file()
    assert not roam_worse.exists() and not green_worse.exists()
    assert playlist.read_bytes() == before.replace(
        _line(music, roam_worse), _line(music, roam_better)
    ).replace(_line(music, green_worse), _line(music, green_better))

    undone = service.invoke("library.duplicates.restore", {"run_id": done["run_id"]})
    assert undone["restored_count"] == 2, undone
    assert roam_worse.is_file() and green_worse.is_file()
    assert playlist.read_bytes() == before


def test_a_second_part_whose_playlist_plan_is_refused_keeps_both_copies(
    mirrored: Mirrored,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music, _drive, _share = mirrored
    library = _two_swaps(mirrored)
    roam_better, roam_worse, green_better, green_worse, playlist, before = library
    approved = _approved(mirrored, library)
    planned = DuplicateReaudit._playlist_plan

    def plan(self: DuplicateReaudit, items: Any, choice: Any) -> Any:
        # The backup original's part, planned after its restore: refused.
        if green_better.exists() and all(item.from_originals for item in items):
            raise ValueError("The local playlist plan changed during the swap.")
        return planned(self, items, choice)

    monkeypatch.setattr(DuplicateReaudit, "_playlist_plan", plan)
    done = _execute(service, approved)

    first, second = _parts(done)
    assert first["status"] == "completed", first
    assert second == {
        "status": "refused",
        "message": "The local playlist plan changed during the swap. Both copies stay.",
    }
    assert done["duplicates_removal"]["status"] == "partial"
    assert roam_better.is_file() and not roam_worse.exists()
    # Both copies of the refused part stay, and so does its playlist line.
    assert green_better.is_file() and green_worse.is_file()
    assert playlist.read_bytes() == before.replace(
        _line(music, roam_worse), _line(music, roam_better)
    )
