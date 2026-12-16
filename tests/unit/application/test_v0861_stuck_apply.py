"""0.8.61 (part stuck-apply): an Apply's checks that took 12 minutes.

On 2026-11-27 an Approve & Apply of one 1.4 MB comedy MP3 said "Reading the file and building
the exact change…" for 12 minutes. The file was not the cause: it has no tag at all, a silent
first frame and a truncated final frame, and every check of it answers in well under a second.
Two walks over the network were: the search for playlists that name the file (every library
folder) and the recovery folder's count, which the Apply's check spelled as the resolved UNC path
of the mapped drive while the background refresh had counted it under the drive's spelling, so
the Apply found no figures and walked the whole folder. Neither walk showed progress or answered
Stop.

These tests cover the file (a synthetic copy of its structure), the one key per recovery folder,
and Stop and progress in both walks.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

import beatneat.application.recovery_capacity as recovery_capacity
import beatneat.filesystem.path_identity as path_identity
from beatneat.application.audio_integrity import inspect_audio_integrity
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.playlist_file_updates import (
    PlaylistReviewStopped,
    plan_playlist_review,
)
from beatneat.application.recovery_capacity import (
    RecoveryUsageCancelled,
    assess_recovery_capacity_for,
    measure_recovery_usage,
    recovery_root_key,
    walk_here,
)
from beatneat.application.truncated_frame_repair import locate_truncated_final_frame
from beatneat.application.write_readiness import media_write_refusal, staging_refusal
from beatneat.audio.id3_writer import ManagedID3Values, require_id3_writable
from beatneat.audio.media import inspect_media
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.scope import ScanRoot

# Every check of the file answers in well under a second; this bound only catches a loop.
_CHECK_SECONDS = 20.0
_FRAME = 417  # MPEG-1 Layer III, 128 kbit/s, 44.1 kHz, no padding


def _untagged_truncated_mp3(path: Path, *, frames: int = 1_200) -> Path:
    """No ID3v2 tag and no ID3v1 trailer, a first frame whose body
    is all zero bytes, and a final frame cut 168 bytes into its declared 417."""

    stream = bytearray(mpeg_frames(layer=3, frames=frames))
    stream[_FRAME * 2 + 10 : _FRAME * 2 + 40] = bytes(range(30))  # a little non-silent audio
    path.write_bytes(bytes(stream[: len(stream) - (_FRAME - 168)]))
    return path


def _values() -> ManagedID3Values:
    return ManagedID3Values(
        title="Synthetic Title",
        artist="Synthetic Artist",
        album_artist="Synthetic Artist",
        album="Synthetic Album",
        track_number=1,
        track_total=5,
        disc_number=None,
        disc_total=None,
        date="1998",
        genre="Novelty",
        composer=None,
        producer=None,
        publisher=None,
    )


def _bounded(call):  # type: ignore[no-untyped-def]
    """``call()`` on a thread; the test fails, instead of hanging, when it does not return."""

    outcome: dict[str, object] = {}

    def run() -> None:
        try:
            outcome["value"] = call()
        except BaseException as exc:  # reported below
            outcome["error"] = exc

    worker = threading.Thread(target=run, daemon=True)
    started = time.monotonic()
    worker.start()
    worker.join(_CHECK_SECONDS)
    assert not worker.is_alive(), f"{call} did not return within {_CHECK_SECONDS} s"
    if "error" in outcome:
        raise outcome["error"]  # type: ignore[misc]
    return outcome.get("value"), time.monotonic() - started


def test_every_check_of_an_untagged_file_with_a_truncated_final_frame_answers_in_time(
    tmp_path: Path,
) -> None:
    path = _untagged_truncated_mp3(tmp_path / "Synthetic Clip.mp3")
    data = path.read_bytes()
    assert not data.startswith(b"ID3") and data[-128:-125] != b"TAG"

    identity, _ = _bounded(lambda: capture_source_identity(path))
    assert identity.size_bytes == len(data)
    inspection, _ = _bounded(lambda: inspect_media(path))
    assert inspection.status == "no_id3"
    assert _bounded(lambda: require_id3_writable(path))[0] is None
    assert _bounded(lambda: media_write_refusal(path))[0] is None
    # The write rehearsed in memory adds a tag to a file that has none: no refusal.
    assert _bounded(lambda: staging_refusal(path, _values()))[0] is None
    truncated, _ = _bounded(lambda: locate_truncated_final_frame(data))
    assert truncated is not None and truncated.end == len(data)
    assert truncated.end - truncated.start == 168

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    status = path.stat()
    with factory() as session:
        record = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=status.st_size,
            modified_time_ns=status.st_mtime_ns,
            status="no_id3",
        )
        session.commit()
    audit, _ = _bounded(lambda: inspect_audio_integrity(record))
    assert audit.state == "fail"
    assert [finding.code for finding in audit.findings] == ["truncated_final_frame"], audit.findings


def test_a_mapped_drive_and_its_unc_path_are_one_recovery_folder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        path_identity, "mapped_drive_roots", lambda: (("\\\\nas\\multimedia\\", "M:\\"),)
    )
    drive = Path("M:\\MP3 Cleaner Recovery\\production")
    unc = Path("\\\\NAS\\Multimedia\\MP3 Cleaner Recovery\\production")
    forward = Path("//nas/multimedia/MP3 Cleaner Recovery/production")
    if os.name == "nt":
        assert recovery_root_key(unc) == recovery_root_key(drive)
        assert recovery_root_key(forward) == recovery_root_key(drive)
    # Another share, or no mapped drive at all, keeps its own key.
    assert recovery_root_key(Path("\\\\nas\\other\\Recovery")) != recovery_root_key(drive)
    monkeypatch.setattr(path_identity, "mapped_drive_roots", lambda: ())
    assert recovery_root_key(unc) != recovery_root_key(drive)


def test_recovery_cache_normalizes_the_configured_parent_components(tmp_path: Path) -> None:
    entered = tmp_path / "unused" / ".." / "backups"
    assert recovery_root_key(entered) == recovery_root_key(tmp_path / "backups")


@pytest.mark.skipif(os.name != "nt", reason="Windows mapped-drive spelling")
def test_the_unc_path_for_the_mapped_drive_root_needs_no_trailing_separator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    share = r"\\example.test\share\backups"
    drive = "R:\\"
    monkeypatch.setattr(path_identity, "mapped_drive_roots", lambda: ((share + "\\", drive),))
    assert recovery_root_key(Path(share)) == recovery_root_key(Path(drive))


def _recovery_tree(root: Path, folders: int = 4) -> Path:
    for index in range(folders):
        folder = root / f"operation-{index}"
        folder.mkdir(parents=True)
        (folder / "backup.mp3").write_bytes(b"x" * (index + 1))
    return root


@pytest.mark.skipif(os.name != "nt", reason="a second spelling of a local folder (Windows)")
def test_figures_counted_under_the_drive_answer_the_apply_that_names_the_unc_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # In a sandbox the background refresh counts the recovery folder under its
    # drive spelling; the Apply's check names the same folder through another prefix (on
    # production the mapped drive's UNC path). "\\?\C:\..." is that second spelling here.
    recovery_capacity.clear_recovery_usage_cache()
    drive = _recovery_tree(tmp_path / "recovery")
    other = Path("\\\\?\\" + str(drive))
    assert other.is_dir()
    prefix = "\\\\?\\" + drive.drive + "\\"
    settings = UserSettings(
        backup_directory=str(drive),
        recovery_usage_check="background_refresh",
        recovery_usage_refresh_minutes=15,
    )
    walks: list[Path] = []
    real_walk = recovery_capacity._walk

    def counted(root: Path, cancelled):  # type: ignore[no-untyped-def]
        walks.append(root)
        return real_walk(root, cancelled)

    monkeypatch.setattr(recovery_capacity, "_walk", counted)
    try:
        measure_recovery_usage(drive)
        assert len(walks) == 1
        # Before 0.8.61 the two spellings were two folders: the check walked again. 0.8.62:
        # even without the mapped-drive table they are one folder (the same volume serial and
        # file id), so the refreshed figures answer: no second walk.
        monkeypatch.setattr(path_identity, "mapped_drive_roots", lambda: ())
        assess_recovery_capacity_for(settings, other, planned_file_count=1, planned_bytes=10)
        assert len(walks) == 1
        recovery_capacity.clear_recovery_usage_cache()
        measure_recovery_usage(drive)
        walks.clear()
        # One key per folder: the refreshed figures answer the check, no walk.
        monkeypatch.setattr(
            path_identity, "mapped_drive_roots", lambda: ((prefix.casefold(), drive.drive + "\\"),)
        )
        assessment = assess_recovery_capacity_for(
            settings, other, planned_file_count=1, planned_bytes=10
        )
        assert assessment.allowed
        assert walks == []
    finally:
        recovery_capacity.clear_recovery_usage_cache()


def test_a_capacity_check_that_waits_for_another_walk_ends_on_stop_and_reports_it(
    tmp_path: Path,
) -> None:
    recovery_capacity.clear_recovery_usage_cache()
    root = _recovery_tree(tmp_path / "recovery")
    key = recovery_root_key(root)
    settings = UserSettings(backup_directory=str(root), recovery_usage_check="walk_when_stale")
    with recovery_capacity._USAGE_CACHE_LOCK:
        recovery_capacity._WALKS_IN_FLIGHT[key] = threading.Event()
        recovery_capacity._WALK_PROGRESS[key] = 1234
    seen: list[int] = []
    stop = threading.Event()
    threading.Timer(0.6, stop.set).start()
    started = time.monotonic()
    try:
        with pytest.raises(RecoveryUsageCancelled):
            assess_recovery_capacity_for(
                settings,
                root,
                planned_file_count=1,
                planned_bytes=10,
                cancelled=stop.is_set,
                progress=seen.append,
            )
    finally:
        with recovery_capacity._USAGE_CACHE_LOCK:
            recovery_capacity._WALKS_IN_FLIGHT.pop(key, None)
            recovery_capacity._WALK_PROGRESS.pop(key, None)
    # It waited up to 10 minutes before 0.8.61, deaf to Stop.
    assert time.monotonic() - started < 5
    assert seen and set(seen) == {1234}


def test_a_capacity_check_walk_reports_its_folders_and_ends_on_stop(tmp_path: Path) -> None:
    recovery_capacity.clear_recovery_usage_cache()
    root = _recovery_tree(tmp_path / "recovery", folders=6)
    settings = UserSettings(backup_directory=str(root), recovery_usage_check="walk_when_stale")
    seen: list[int] = []
    try:
        assessment = assess_recovery_capacity_for(
            settings, root, planned_file_count=1, planned_bytes=10, progress=seen.append
        )
        assert assessment.allowed
        assert seen and seen == sorted(seen) and seen[-1] >= 6
        assert recovery_capacity.recovery_walk_progress(root) is None
        recovery_capacity.clear_recovery_usage_cache()
        with pytest.raises(RecoveryUsageCancelled):
            assess_recovery_capacity_for(
                settings,
                root,
                planned_file_count=1,
                planned_bytes=10,
                cancelled=lambda: True,
            )
    finally:
        recovery_capacity.clear_recovery_usage_cache()


def test_the_walk_in_a_child_process_reports_its_folders(tmp_path: Path) -> None:
    root = _recovery_tree(tmp_path / "recovery", folders=3)
    seen: list[int] = []
    counted = recovery_capacity._walk_in_child_process(root, None, seen.append)
    assert counted == walk_here(root, None)
    assert seen and all(folders >= 1 for folders in seen)


def test_the_playlist_search_reports_its_folders_and_ends_between_two_on_stop(
    tmp_path: Path,
) -> None:
    library = tmp_path / "library"
    for index in range(8):
        (library / f"Artist {index}" / "Album").mkdir(parents=True)
    song = library / "Artist 0" / "Album" / "Song.mp3"
    song.write_bytes(b"audio")
    (library / "Artist 3" / "mix.m3u").write_text(
        "#EXTM3U\n..\\Artist 0\\Album\\Song.mp3\n", encoding="utf-8"
    )
    changes = {song: song.with_name("Artist - Song.mp3")}
    seen: list[int] = []
    review = plan_playlist_review((ScanRoot(library, True),), changes, progress=seen.append)
    assert seen == list(range(1, len(seen) + 1)) and len(seen) >= 17
    assert [edit.path.name for edit in review.edits] == ["mix.m3u"]

    asked: list[int] = []

    def stop_after_three() -> bool:
        asked.append(1)
        return len(asked) > 3

    with pytest.raises(PlaylistReviewStopped):
        plan_playlist_review((ScanRoot(library, True),), changes, cancelled=stop_after_three)
    assert len(asked) == 4
