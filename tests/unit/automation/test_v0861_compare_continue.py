"""0.8.61: a Duplicates comparison continues from where it paused.

A comparison of the whole library now keeps a checkpoint in the
cache folder: a Pause holds it at a group boundary, and Continue (after a restart too) compares
from the next group, with the result an uninterrupted comparison gives. Synthetic fixtures only.
"""

from __future__ import annotations

import json
import shutil
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TPE2, TRCK
from sqlalchemy import text

from beatneat.application import duplicate_copies
from beatneat.application.duplicate_copies import DuplicateCopiesAuditor
from beatneat.application.job_progress import percent_of
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation import duplicate_compare_checkpoint as checkpoints
from beatneat.automation.duplicate_compare_checkpoint import (
    JOURNAL_NAME,
    PARTIAL_NAME,
    RUNNING_NAME,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths

ALBUM = ("Neon Atlas", "Afterglow", ("Dawn", "Glass", "Harbour", "Lanterns", "Undertow"))
SINGLES = ("First song", "Second song", "Third song", "Fourth song", "Fifth song", "Sixth song")


def _mp3(path: Path, *, title: str, frames: int, album: str, track: str | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=[ALBUM[0]]))
    tags.add(TPE2(encoding=3, text=[ALBUM[0]]))
    tags.add(TALB(encoding=3, text=[album]))
    if track is not None:
        tags.add(TRCK(encoding=3, text=[track]))
    tags.save(path, v2_version=3)
    with path.open("ab") as stream:
        stream.write(mpeg_frames(layer=3, frames=frames, kbps=128))
    return path


def _library(base: Path) -> tuple[AppPaths, Path]:
    """A whole album with an exact copy elsewhere (album groups the whole-album rules hold to the
    end) and loose songs each with a copy (groups written as they are compared)."""

    paths = AppPaths.from_base(base / "app")
    music = base / "Music"
    artist, album, titles = ALBUM
    count = len(titles)
    for number, title in enumerate(titles, start=1):
        kept = _mp3(
            music / "Main Library" / artist / album / f"{number:02d} {title}.mp3",
            title=title,
            frames=300 + 40 * number,
            album=album,
            track=f"{number}/{count}",
        )
        copy = music / "Device Copies" / artist / album / kept.name
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(kept, copy)
    for index, title in enumerate(SINGLES):
        kept = _mp3(
            music / "Main Library" / "Singles" / f"{title}.mp3",
            title=title,
            frames=520 + 40 * index,
            album=f"{title} (single)",
        )
        copy = music / "Device Copies" / "Singles" / kept.name
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(kept, copy)
    return paths, music


def _open(paths: AppPaths, music: Path, *, scan: bool = False) -> AutomationService:
    service = AutomationService.open(paths)
    if scan:
        service.update_settings(
            {
                "backup_directory": str(paths.data_dir.parent / "backups"),
                "duplicate_copies_location_priority": [
                    str(music / "Main Library"),
                    "*",
                    str(music / "Device Copies"),
                ],
            }
        )
        service.add_root(music)
        service.scan(roots=[music])
    return service


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, AppPaths, Path]]:
    paths, music = _library(tmp_path)
    service = _open(paths, music, scan=True)
    try:
        yield service, paths, music
    finally:
        service.close()


# What says how long a measurement took or how fresh a verdict is (an earlier comparison's,
# remembered), not what the comparison decided.
_VOLATILE = frozenset({"analysis_seconds", "integrity_checked"})


def _groups(service: AutomationService) -> list[dict[str, Any]]:
    """Every saved group, in order, as the comparison decided it: its whole saved record."""

    page = service.audit_duplicate_copies(patterns="saved", limit=1_000)
    assert page["compared"]
    return [json.loads(json.dumps(item), object_hook=_decided) for item in page["items"]]


def _decided(document: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in document.items() if name not in _VOLATILE}


def _summary(service: AutomationService) -> dict[str, Any]:
    return dict(service.audit_duplicate_copies(patterns="saved")["summary"])


class _Compared:
    """Each look-alike group the comparison compares (by its first file), and whether it was the
    main pass or a held album group's replay."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.main: list[str] = []
        self.replayed: list[str] = []
        real = DuplicateCopiesAuditor.audit_cluster

        def audit_cluster(auditor: DuplicateCopiesAuditor, cluster: Any) -> Any:
            key = min(row.path for row in cluster)
            replaying = isinstance(auditor.budget, checkpoints._ReplayBudget)
            (self.replayed if replaying else self.main).append(key)
            return real(auditor, cluster)

        monkeypatch.setattr(DuplicateCopiesAuditor, "audit_cluster", audit_cluster)

    def clear(self) -> None:
        self.main.clear()
        self.replayed.clear()


def _uninterrupted(service: AutomationService) -> tuple[list[dict[str, Any]], dict[str, Any], int]:
    """The library compared in one go: what a paused and continued comparison must give."""

    page = service.audit_duplicate_copies(patterns="compare")
    assert page["compared"] and not page["paused"]
    assert page["checkpoint"]["continued_from"] is None
    return _groups(service), _summary(service), int(page["clusters_total"])


def test_pause_mid_comparison_then_continue_repeats_and_skips_no_group(
    library: tuple[AutomationService, AppPaths, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, paths, _music = library
    expected, expected_summary, total = _uninterrupted(service)
    compared = _Compared(monkeypatch)
    assert total >= 8

    saved = service.audit_duplicate_copies(patterns="saved")["comparison_id"]

    paused = service.audit_duplicate_copies(patterns="compare", max_groups=3)

    # Paused: the saved comparison stays the last complete one until this one is complete.
    assert paused["paused"] and paused["comparison_id"] == saved
    checkpoint = paused["checkpoint"]
    assert checkpoint["exists"] and checkpoint["paused"] and checkpoint["can_continue"]
    assert (checkpoint["groups_done"], checkpoint["groups_total"]) == (3, total)
    assert checkpoint["percent"] == percent_of(3, total)
    assert (paths.cache_dir / PARTIAL_NAME).is_file()
    assert (paths.cache_dir / JOURNAL_NAME).is_file()
    assert not (paths.cache_dir / RUNNING_NAME).exists()
    first = list(compared.main)
    assert len(first) == 3
    compared.clear()
    status = service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]
    assert status["groups_done"] == 3 and status["can_continue"]

    progress: list[tuple[int, int | None]] = []
    page = service.audit_duplicate_copies(
        patterns="compare",
        from_checkpoint="continue",
        progress=lambda done, all_, _message: progress.append((done, all_)),
    )

    assert page["compared"] and not page["paused"]
    assert page["checkpoint"]["continued_from"] == 3
    assert not page["checkpoint"]["exists"]
    assert not (paths.cache_dir / PARTIAL_NAME).exists()
    assert not (paths.cache_dir / JOURNAL_NAME).exists()
    # The second segment begins at group 4 of the total: none compared again, none skipped.
    assert not set(first) & set(compared.main)
    assert len(first) + len(compared.main) == total
    # Only the album groups the first segment held are decided again, from what it measured.
    assert set(compared.replayed) <= set(first)
    # Its progress counts on from the groups compared before the pause.
    assert progress and min(done for done, all_ in progress if all_ == total) == 3
    assert progress[-1] == (total, total)
    assert _groups(service) == expected
    assert _summary(service) == expected_summary


def test_a_held_album_group_is_decided_again_without_reading_its_files(
    library: tuple[AutomationService, AppPaths, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _paths, _music = library
    expected, _summary_expected, total = _uninterrupted(service)
    compared = _Compared(monkeypatch)
    service.audit_duplicate_copies(patterns="compare", max_groups=total - 1)
    held = list(compared.main)
    compared.clear()
    reads: list[str] = []
    for name in ("_hash_file",):
        real = getattr(duplicate_copies.FileReader, name)

        def counting(reader: Any, path: str, *args: Any, _real: Any = real) -> Any:
            reads.append(path)
            return _real(reader, path, *args)

        monkeypatch.setattr(duplicate_copies.FileReader, name, counting)

    service.audit_duplicate_copies(patterns="compare", from_checkpoint="continue")

    assert compared.replayed, "the album groups were held for the whole-album rules"
    replayed_files = {path for path in compared.replayed}
    assert not replayed_files & set(reads)
    assert set(compared.replayed) <= set(held)
    assert _groups(service) == expected


def test_continue_after_a_restart_gives_the_uninterrupted_result(
    library: tuple[AutomationService, AppPaths, Path], tmp_path: Path
) -> None:
    service, paths, music = library
    expected, expected_summary, _total = _uninterrupted(service)
    service.audit_duplicate_copies(patterns="compare", max_groups=5)
    service.close()

    again = _open(paths, music)
    try:
        status = again.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]
        assert status["paused"] and status["can_continue"] and status["groups_done"] == 5
        page = again.audit_duplicate_copies(patterns="compare")  # auto: continues

        assert page["checkpoint"]["continued_from"] == 5
        assert _groups(again) == expected
        assert _summary(again) == expected_summary
    finally:
        again.close()
    service.close = lambda: None  # type: ignore[method-assign]


def test_an_interrupted_comparison_continues_from_its_last_checkpoint(
    library: tuple[AutomationService, AppPaths, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The app or the server stopped mid-comparison (no Pause): the last checkpoint holds."""

    service, paths, music = library
    expected, _summary_expected, total = _uninterrupted(service)
    monkeypatch.setattr(checkpoints, "BATCH_GROUPS", 2)
    seen: list[int] = []

    def crash(done: int, all_: int | None, _message: str) -> None:
        seen.append(done)
        if all_ == total and done >= 6:
            raise RuntimeError("the process ended")

    _reporting_every_group(monkeypatch)
    with pytest.raises(RuntimeError):
        service.audit_duplicate_copies(patterns="compare", progress=crash)
    service.close()
    service.close = lambda: None  # type: ignore[method-assign]

    again = _open(paths, music)
    try:
        status = again.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]
        assert status["interrupted"] and not status["paused"] and status["can_continue"]
        assert 4 <= status["groups_done"] <= 6
        again.audit_duplicate_copies(patterns="compare", from_checkpoint="continue")
        assert _groups(again) == expected
    finally:
        again.close()


def _reporting_every_group(monkeypatch: pytest.MonkeyPatch) -> Any:
    """``run_audit`` that reports after every group (the real one reports every 25)."""

    real = duplicate_copies.run_audit

    def run_audit(auditor: Any, clusters: Any, **options: Any) -> Any:
        progress = options.pop("progress", None)
        on_items = options.pop("on_items", None)
        done = 0

        def each(items: Any) -> None:
            nonlocal done
            if on_items is not None:
                on_items(items)
            done += 1
            if progress is not None:
                progress(done, len(clusters), "Look-alike groups compared.")

        return real(auditor, clusters, on_items=each, **options)

    from beatneat.automation import duplicate_copy_operations

    monkeypatch.setattr(duplicate_copy_operations, "run_audit", run_audit)
    return run_audit


def test_changed_settings_refuse_to_continue_with_a_plain_reason(
    library: tuple[AutomationService, AppPaths, Path], tmp_path: Path
) -> None:
    service, _paths, music = library
    service.audit_duplicate_copies(patterns="compare", max_groups=2)
    service.update_settings(
        {"duplicate_copies_location_priority": [str(music / "Device Copies"), "*"]}
    )

    status = service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]
    assert status["exists"] and not status["can_continue"]
    assert status["cannot_continue"] == "settings_changed"
    assert status["reason"].startswith("The comparison settings changed since it started")
    with pytest.raises(ValueError, match="can't continue: The comparison settings changed"):
        service.audit_duplicate_copies(patterns="compare", from_checkpoint="continue")
    # Refused, so kept: the same reason the next time.
    assert service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]["exists"]

    # The API's default sets a comparison that can't continue aside and begins at group 1.
    page = service.audit_duplicate_copies(patterns="compare")
    assert page["compared"] and page["checkpoint"]["set_aside"] == "settings_changed"
    assert page["checkpoint"]["continued_from"] is None


def test_a_library_change_while_paused_refuses_to_continue(
    library: tuple[AutomationService, AppPaths, Path],
) -> None:
    service, _paths, _music = library
    service.audit_duplicate_copies(patterns="compare", max_groups=2)
    with service.session_factory.begin() as session:
        session.execute(
            text(
                "UPDATE inventory_records SET error_message = error_message "
                "WHERE id = (SELECT min(id) FROM inventory_records)"
            )
        )

    status = service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]
    assert status["cannot_continue"] == "library_changed"
    assert "The library changed since the comparison started" in status["reason"]
    with pytest.raises(ValueError, match="The library changed since the comparison started"):
        service.audit_duplicate_copies(patterns="compare", from_checkpoint="continue")


def test_a_library_write_during_the_first_segment_also_refuses_to_continue(
    library: tuple[AutomationService, AppPaths, Path],
) -> None:
    """0.8.60 keeps and marks a comparison another process wrote during; a paused one whose
    library changed meanwhile can't be continued (its groups so far are of the old library)."""

    service, _paths, _music = library
    wrote: list[bool] = []

    def write(_done: int, _total: int | None, _message: str) -> None:
        if not wrote:
            wrote.append(True)
            with service.session_factory.begin() as session:
                session.execute(text("UPDATE inventory_records SET error_message = error_message"))

    service.audit_duplicate_copies(patterns="compare", max_groups=2, progress=write)

    assert wrote
    status = service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]
    assert status["cannot_continue"] == "library_changed"


def test_an_audio_quality_analysis_meanwhile_continues_and_marks_the_result_changed(
    library: tuple[AutomationService, AppPaths, Path], tmp_path: Path
) -> None:
    """The automation server's audio-quality analysis beside a paused comparison.
    Continue goes on, and the result is kept and marked as 0.8.60 marks it."""

    service, _paths, _music = library
    expected, _summary_expected, _total = _uninterrupted(service)
    service.audit_duplicate_copies(patterns="compare", max_groups=2)
    with service.session_factory.begin() as session:
        session.execute(
            text("UPDATE data_generations SET generation = generation + 1 WHERE name = :name"),
            {"name": "audio_quality"},
        )

    status = service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]
    assert status["can_continue"] and status["changed_while_comparing"]
    page = service.audit_duplicate_copies(patterns="compare", from_checkpoint="continue")

    assert page["compared"] and page["changed_while_comparing"] and page["stale"]
    assert _groups(service) == expected


def test_start_over_sets_the_paused_comparison_aside_and_begins_at_the_first_group(
    library: tuple[AutomationService, AppPaths, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _paths, _music = library
    service.audit_duplicate_copies(patterns="compare", max_groups=3)
    compared = _Compared(monkeypatch)

    page = service.audit_duplicate_copies(patterns="compare", from_checkpoint="start_over")

    assert page["compared"] and page["checkpoint"]["set_aside"] == "start_over"
    assert page["checkpoint"]["continued_from"] is None
    assert len(compared.main) == page["clusters_total"] and not compared.replayed


def test_cancel_discards_the_paused_comparison_and_keeps_the_saved_one(
    library: tuple[AutomationService, AppPaths, Path],
) -> None:
    service, paths, _music = library
    saved = service.audit_duplicate_copies(patterns="compare")
    service.audit_duplicate_copies(patterns="compare", from_checkpoint="start_over", max_groups=2)

    result = service.audit_duplicate_copies(patterns="checkpoint", control="cancel")

    assert result["discarded"] and not result["checkpoint"]["exists"]
    assert not (paths.cache_dir / PARTIAL_NAME).exists()
    assert (
        service.audit_duplicate_copies(patterns="saved")["comparison_id"] == saved["comparison_id"]
    )
    with pytest.raises(ValueError, match="There is no paused comparison to continue"):
        service.audit_duplicate_copies(patterns="compare", from_checkpoint="continue")


def test_another_process_pauses_or_cancels_the_running_comparison(
    library: tuple[AutomationService, AppPaths, Path],
) -> None:
    """``patterns: "checkpoint"`` with ``control`` asks the comparison running elsewhere (the
    automation server, a window) to pause at its next group boundary; ``stop`` is a deprecated
    alias of ``pause``."""

    service, _paths, _music = library
    asked: list[dict[str, Any]] = []

    def ask(kind: str) -> Any:
        def progress(_done: int, _total: int | None, message: str) -> None:
            if message == "Look-alike groups compared." and not asked:
                asked.append(service.audit_duplicate_copies(patterns="checkpoint", control=kind))

        return progress

    paused = service.audit_duplicate_copies(patterns="compare", progress=ask("stop"))
    assert asked[0]["requested"] and asked[0]["control"] == "pause"
    # It holds after the groups already in progress (at most two per lane), never later.
    done = paused["checkpoint"]["groups_done"]
    assert paused["paused"] and 1 <= done <= 1 + 2 * 4 < paused["checkpoint"]["groups_total"]

    asked.clear()
    cancelled = service.audit_duplicate_copies(
        patterns="compare", from_checkpoint="continue", progress=ask("cancel")
    )
    assert asked[0]["requested"]
    assert not cancelled["paused"] and cancelled["checkpoint"]["set_aside"] == "cancelled"
    assert not cancelled["checkpoint"]["exists"] and not cancelled["compared"]


def test_one_comparison_at_a_time(library: tuple[AutomationService, AppPaths, Path]) -> None:
    service, paths, _music = library
    lock = paths.cache_dir / RUNNING_NAME
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(json.dumps({"pid": 1}), encoding="utf-8")

    with pytest.raises(ValueError, match="Another duplicates comparison is running"):
        service.audit_duplicate_copies(patterns="compare")
    assert service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]["running"]


def test_a_stale_lock_is_taken_over(
    library: tuple[AutomationService, AppPaths, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, paths, _music = library
    lock = paths.cache_dir / RUNNING_NAME
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(checkpoints, "RUNNING_STALE_SECONDS", -1.0)

    assert service.audit_duplicate_copies(patterns="compare")["compared"]
    assert not lock.exists()


def test_a_saved_read_reports_the_paused_comparison(
    library: tuple[AutomationService, AppPaths, Path],
) -> None:
    service, _paths, _music = library
    assert service.audit_duplicate_copies(patterns="saved")["checkpoint"] == {
        "exists": False,
        "running": False,
        "can_continue": False,
    }
    service.audit_duplicate_copies(patterns="compare", max_groups=4)

    saved = service.audit_duplicate_copies(patterns="saved")

    assert not saved["compared"]
    assert saved["checkpoint"]["paused"] and saved["checkpoint"]["groups_done"] == 4


def test_the_arguments_are_checked(library: tuple[AutomationService, AppPaths, Path]) -> None:
    service, _paths, _music = library
    with pytest.raises(ValueError, match="'auto', 'continue' or 'start_over'"):
        service.audit_duplicate_copies(patterns="compare", from_checkpoint="restart")
    with pytest.raises(ValueError, match="at least one group"):
        service.audit_duplicate_copies(patterns="compare", max_groups=0)
    with pytest.raises(ValueError, match="'pause' or 'cancel'"):
        service.audit_duplicate_copies(patterns="checkpoint", control="restart")


def test_a_comparison_that_fails_before_its_first_group_leaves_no_checkpoint(
    library: tuple[AutomationService, AppPaths, Path],
) -> None:
    service, paths, _music = library

    def fail(_done: int, total: int | None, _message: str) -> None:
        if total is None:
            raise RuntimeError("the library could not be read")

    with pytest.raises(RuntimeError):
        service.audit_duplicate_copies(patterns="compare", progress=fail)

    assert not service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"]["exists"]
    assert not (paths.cache_dir / PARTIAL_NAME).exists()
    assert not (paths.cache_dir / RUNNING_NAME).exists()


@pytest.mark.parametrize("workers", (1, 4))
def test_ordered_reads_stop_starting_items_and_hand_on_those_in_progress(workers: int) -> None:
    from beatneat.application.batch_reads import ordered_reads

    started: list[int] = []
    asked = threading.Event()

    def read(item: int) -> int:
        started.append(item)
        return item

    seen: list[int] = []
    for result in ordered_reads(read, list(range(100)), workers=workers, stop=asked.is_set):
        seen.append(result)
        if result == 10:
            asked.set()

    # In order, none skipped: every item started is handed on, then the reads end.
    assert seen == list(range(len(seen))) and sorted(started) == seen
    assert 11 <= len(seen) <= 11 + 2 * workers
