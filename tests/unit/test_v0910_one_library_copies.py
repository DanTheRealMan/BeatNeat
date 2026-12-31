"""0.9.10: a copy of a song is a file of your library.

A hidden file, or one in a folder that is no longer saved, was the "better copy" of a song in
Duplicates, Look-alikes and Auto Deduplicate: the song's only copy in the library then went to
recovery, and the song was gone from every page and from Plex. Neither may such a file keep a new
song out of the library (intake), nor hold a decision about the copies that are in it.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select, text
from tests.unit.application.test_v099_audio_origins import Shelf, shelf  # noqa: F401
from tests.unit.automation.test_v0761_duplicate_copies import (  # noqa: F401
    _audit,
    _copies,
    _fingerprint,
    _mp3,
    library,
)

from beatneat.application.duplicate_copies import AuditSettings, load_rows
from beatneat.application.duplicate_service import DuplicateAnalysisService
from beatneat.application.intake_inbox import IntakeFile
from beatneat.automation.intake_operations import _comparisons
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.models import DuplicateRecoveryEventModel
from beatneat.db.repositories import normalize_path

DIGEST = "f" * 64
SHELF = "Main Library/Ann"


def _hide(service: AutomationService, path: Path) -> Path:
    """The file and its record under a name with a dot, as before the next scan."""

    hidden = path.with_name(f".{path.name}")
    os.rename(path, hidden)
    with service.engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE inventory_records SET path = :path, normalized_path = :key, "
                "filename = :name WHERE normalized_path = :old"
            ),
            {
                "path": str(hidden),
                "key": normalize_path(hidden),
                "name": hidden.name,
                "old": normalize_path(path),
            },
        )
    return hidden


def _forget(service: AutomationService, folder: Path) -> None:
    """The folder is no longer saved; the records of its files stay."""

    with service.engine.begin() as connection:
        connection.execute(text("DELETE FROM scan_roots WHERE path = :path"), {"path": str(folder)})


def _stranger(service: AutomationService, music: Path, place: str, **audio: Any) -> Path:
    """A much better copy of the song that is not in the library, though BeatNeat knows it."""

    made = {"title": "Low Tide", "kbps": 320, "marker": b"BBBB", **audio}
    if place == "hidden":
        path = _mp3(music / SHELF / "Low Tide 320.mp3", **made)
        service.scan(roots=[music])
        return _hide(service, path)
    folder = music.parent / "Old folder"
    path = _mp3(folder / "Ann" / "Low Tide.mp3", **made)
    service.add_root(folder)
    service.scan(roots=[music, folder])
    _forget(service, folder)
    return path


def _compare_copies(service: AutomationService, mine: Path, other: Path) -> None:
    assert _copies(_audit(service)) == []
    plan = service.preview_duplicate_copies_removal(paths=[mine, other])
    assert plan["refused_files"] == [
        {
            "path": str(other),
            "reason": "not_current_inventory",
            "message": plan["refused_files"][0]["message"],
        }
    ]
    if plan["confirmation_id"] is not None:
        service.execute_duplicate_copies_removal(
            paths=[mine, other], confirmation_id=plan["confirmation_id"]
        )


def _one_look_alike(service: AutomationService, mine: Path, _other: Path) -> None:
    assert DuplicateAnalysisService(service.session_factory).list_groups() == ()
    with pytest.raises(ValueError):
        service.preview_duplicate_recycle(DIGEST, mine)


def _auto_deduplicate(service: AutomationService, _mine: Path, _other: Path) -> None:
    with pytest.raises(ValueError, match="No current duplicate groups"):
        service.preview_auto_deduplicate()


def _batches(service: AutomationService, mine: Path, other: Path) -> None:
    plan = service.preview_duplicate_copies_batches(paths=[mine, other])
    assert plan["batches"] == []


WAYS: dict[str, Callable[[AutomationService, Path, Path], None]] = {
    "compare_copies": _compare_copies,
    "one_look_alike": _one_look_alike,
    "auto_deduplicate": _auto_deduplicate,
    "batches": _batches,
}


@pytest.mark.parametrize("place", ["outside", "hidden"])
@pytest.mark.parametrize("way", list(WAYS))
def test_the_library_keeps_its_copy(
    library: tuple[AutomationService, Path],  # noqa: F811
    way: str,
    place: str,
) -> None:
    service, music = library
    mine = _mp3(music / SHELF / "Low Tide.mp3", title="Low Tide", kbps=128)
    other = _stranger(service, music, place)
    _fingerprint(service, [mine, other], DIGEST)

    WAYS[way](service, mine, other)

    assert mine.exists() and other.exists()
    with service.session_factory() as session:
        moved = session.scalar(select(func.count()).select_from(DuplicateRecoveryEventModel))
    assert moved == 0


@pytest.mark.parametrize("place", ["outside", "hidden"])
@pytest.mark.parametrize("verdict", ["fail", None])
def test_a_copy_that_is_not_in_the_library_holds_no_group(
    library: tuple[AutomationService, Path],  # noqa: F811
    place: str,
    verdict: str | None,
) -> None:
    """Damaged, or never measured: it would be the one that stays, and hold the other two."""

    service, music = library
    # The bit rate decides before damage does, so the stranger would lead.
    service.update_settings({"duplicate_copies_quality_order": "lossless_bitrate_integrity"})
    good = _mp3(music / SHELF / "Low Tide.mp3", title="Low Tide", kbps=192)
    poor = _mp3(music / "Device Copies" / "Low Tide.mp3", title="Low Tide", kbps=128)
    other = _stranger(service, music, place)
    _fingerprint(service, [good, poor, other], DIGEST)
    with service.engine.begin() as connection:
        connection.execute(
            text("UPDATE inventory_records SET audio_integrity_state = :state WHERE path = :path"),
            {"state": verdict or "not_checked", "path": str(other)},
        )

    (group,) = _copies(_audit(service))
    assert group["kept_path"] == str(good) and group["removable"]
    assert [member["path"] for member in group["members"]] == [str(good), str(poor)]
    paths = [good, poor, other]
    plan = service.preview_duplicate_copies_removal(paths=paths)
    service.execute_duplicate_copies_removal(paths=paths, confirmation_id=plan["confirmation_id"])

    assert good.exists() and other.exists() and not poor.exists()


def test_the_folder_comes_back_and_so_does_its_copy(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    """Nothing was forgotten about the files that were left out."""

    service, music = library
    mine = _mp3(music / SHELF / "Low Tide.mp3", title="Low Tide", kbps=128)
    other = _stranger(service, music, "outside")
    _fingerprint(service, [mine, other], DIGEST)
    assert [Path(row.path) for row in load_rows(service.session_factory)] == [mine]
    service.add_root(other.parent.parent)
    (group,) = _copies(_audit(service))
    assert group["kept_path"] == str(other)


@pytest.mark.parametrize("place", ["library", "outside", "hidden"])
def test_an_arrival_is_compared_with_the_library_only(shelf: Shelf, place: str) -> None:  # noqa: F811
    service = shelf.service
    arrival = shelf.source
    folder = shelf.music if place != "outside" else shelf.music.parent / "Old folder"
    owned = folder / "C" / "Low Tide.mp3"
    owned.parent.mkdir(parents=True)
    shutil.copyfile(arrival, owned)
    if place == "outside":
        service.add_root(folder)
        service.scan(roots=[shelf.music, folder])
        _forget(service, folder)
    else:
        shelf.scan()
    if place == "hidden":
        owned = _hide(service, owned)
    _fingerprint(service, [arrival, owned], DIGEST)
    facts = arrival.stat()

    counts = _comparisons(
        service,
        [IntakeFile(arrival, facts.st_size, facts.st_mtime_ns)],
        (Path(os.path.normcase(arrival.parent)),),
        AuditSettings.from_user_settings(UserSettings()),
        shelf.origins(),
    )
    assert counts == {"duplicate" if place == "library" else "new": 1}
