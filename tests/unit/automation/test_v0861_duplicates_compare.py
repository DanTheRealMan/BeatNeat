"""0.8.61: a duplicates comparison while another process writes the database.

A Duplicates comparison failed in a read-only window beside the automation server:
the server analysed audio quality and re-audited past removals while the window compared, and
the comparison ended with "The library changed while comparing copies" after all its work, on
every try. The comparison is now saved, under the generation it started from, and reads as stale
("changed while comparing"); a pattern removal still asks for a fresh comparison. Windows'
refusal to replace a snapshot another handle holds open is waited out. Synthetic fixtures only.
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1
from sqlalchemy import text

from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation import duplicate_pattern_snapshot
from beatneat.automation.duplicate_pattern_snapshot import SNAPSHOT_NAME
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths


def _mp3(path: Path, *, title: str, frames: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=["Neon Atlas"]))
    tags.add(TALB(encoding=3, text=["Afterglow"]))
    tags.save(path, v2_version=3)
    with path.open("ab") as stream:
        stream.write(mpeg_frames(layer=3, frames=frames, kbps=128))
    return path


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, Path]]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    service.update_settings(
        {
            "backup_directory": str(tmp_path / "backups"),
            "duplicate_copies_location_priority": [
                str(music / "Main Library"),
                "*",
                str(music / "Device Copies"),
            ],
        }
    )
    service.add_root(music)
    for index, title in enumerate(("First song", "Second song")):
        kept = _mp3(music / "Main Library" / f"{title}.mp3", title=title, frames=380 + 20 * index)
        other = music / "Device Copies" / kept.name
        other.parent.mkdir(exist_ok=True)
        shutil.copyfile(kept, other)
    service.scan(roots=[music])
    try:
        yield service, music
    finally:
        service.close()


def _another_process_writes(service: AutomationService) -> None:
    """What the automation server's audio-quality analysis or re-audit does to the comparison's
    generation: a write to a table the comparison depends on (here the inventory)."""

    with service.session_factory.begin() as session:
        session.execute(
            text(
                "UPDATE inventory_records SET error_message = error_message "
                "WHERE id = (SELECT min(id) FROM inventory_records)"
            )
        )


def test_a_write_during_the_comparison_saves_it_as_stale(
    library: tuple[AutomationService, Path],
) -> None:
    service, _music = library
    wrote: list[bool] = []

    def progress(_done: int, _total: int | None, _message: str) -> None:
        if not wrote:
            wrote.append(True)
            _another_process_writes(service)

    page = service.audit_duplicate_copies(patterns="compare", progress=progress)

    assert wrote
    # Until 0.8.61: ValueError "The library changed while comparing copies. Compare again."
    assert page["compared"] and page["changed_while_comparing"]
    assert page["stale"]
    assert page["matching"] == 2 and page["count"] == 2
    saved = service.audit_duplicate_copies(patterns="saved")
    assert saved["compared"] and saved["stale"]
    assert saved["comparison_id"] == page["comparison_id"]
    assert not saved["changed_while_comparing"]
    # A pattern removal still needs a comparison that is not stale.
    with pytest.raises(ValueError, match="Compare the library again"):
        service.preview_duplicate_copies_batches(pattern=page["items"][0]["pattern"])


def test_a_write_as_the_comparison_is_published_reads_as_stale_and_changed(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """T0971: a write after the check before publication, while the snapshot is renamed."""

    service, _music = library
    real_replace = duplicate_pattern_snapshot.os.replace
    wrote: list[bool] = []

    def replace(source: object, target: object) -> None:
        if not wrote:
            wrote.append(True)
            _another_process_writes(service)
        real_replace(source, target)  # type: ignore[arg-type]

    monkeypatch.setattr(duplicate_pattern_snapshot.os, "replace", replace)

    page = service.audit_duplicate_copies(patterns="compare")

    assert wrote
    # Until T0971: stale False and changed_while_comparing False.
    assert page["compared"] and page["stale"] and page["changed_while_comparing"]
    assert page["matching"] == 2
    saved = service.audit_duplicate_copies(patterns="saved")
    assert saved["stale"] and saved["comparison_id"] == page["comparison_id"]


def test_a_quiet_comparison_is_fresh_and_says_nothing_changed(
    library: tuple[AutomationService, Path],
) -> None:
    service, _music = library

    page = service.audit_duplicate_copies(patterns="compare")

    assert page["compared"] and not page["stale"]
    assert page["changed_while_comparing"] is False
    assert page["matching"] == 2


def test_a_snapshot_held_open_elsewhere_is_replaced_once_it_is_released(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music = library
    service.audit_duplicate_copies(patterns="compare")
    real_replace = duplicate_pattern_snapshot.os.replace
    refusals: list[str] = []

    def replace(source: object, target: object) -> None:
        if len(refusals) < 3:
            refusals.append(str(target))
            raise PermissionError(13, "Access is denied", str(target))
        real_replace(source, target)  # type: ignore[arg-type]

    monkeypatch.setattr(duplicate_pattern_snapshot.os, "replace", replace)
    monkeypatch.setattr(duplicate_pattern_snapshot, "_REPLACE_PAUSE_SECONDS", 0.0)

    page = service.audit_duplicate_copies(patterns="compare")

    assert len(refusals) == 3 and refusals[0].endswith(SNAPSHOT_NAME)
    assert page["compared"] and not page["stale"] and page["matching"] == 2
    leftovers = [
        path.name
        for path in service.paths.cache_dir.iterdir()
        if path.name != SNAPSHOT_NAME and path.name.startswith("tmp")
    ]
    assert leftovers == []


def test_a_snapshot_held_open_for_too_long_fails_and_keeps_the_last_comparison(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music = library
    first = service.audit_duplicate_copies(patterns="compare")

    def replace(_source: object, target: object) -> None:
        raise PermissionError(13, "Access is denied", str(target))

    monkeypatch.setattr(duplicate_pattern_snapshot.os, "replace", replace)
    monkeypatch.setattr(duplicate_pattern_snapshot, "_REPLACE_PAUSE_SECONDS", 0.0)

    with pytest.raises(PermissionError):
        service.audit_duplicate_copies(patterns="compare")
    saved = service.audit_duplicate_copies(patterns="saved")
    assert saved["comparison_id"] == first["comparison_id"]
