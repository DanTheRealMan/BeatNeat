"""0.8.64: a desktop write's room in the recovery folder goes back when no write takes it.

0.8.63 gave each Review Apply's capacity reservation one owner (``ApplyReservation``). The other
desktop write flows still held the room their checks reserved until the next count of the folder:
a declined cover or rename preview, a preview the window closed under, and an Auto Deduplicate
run that stopped part-way (its groups not removed). Now each flow's checks hold their room in one
owner, which gives it back exactly once when no write takes it, and keeps only what a write left
in recovery. The tests count reservations (never time them). Synthetic files only.
"""

from __future__ import annotations

import hashlib
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtWidgets import QListWidget, QMessageBox, QTableView
from tests.ui.test_main_window import _ONE_PIXEL_PNG
from tests.ui.test_v0863_recovery_recheck_ui import _backups, _reservations

import beatneat.application.recovery_capacity as recovery_capacity
from beatneat.application.album_artwork_cohort import AlbumArtworkCohort
from beatneat.application.artwork_mutation import ArtworkMutationError, ArtworkProvenance
from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.application.duplicate_recycle import DuplicateRecycleReceipt
from beatneat.application.filename_rename import (
    FilenameRenameError,
    FilenameRenameService,
)
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import RootRepository
from beatneat.domain.scope import ScanRoot
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.ui import artwork_apply_controller as artwork_module
from beatneat.ui import filename_rename_controller as rename_module
from beatneat.ui import look_alikes_controller as look_alikes_module
from beatneat.ui.background_workers import ScanCancellationToken
from beatneat.ui.look_alikes_controller import AutoDeduplicateGroupPlan
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_records import BundledArtworkApply

_WAIT_MS = 30_000


@pytest.fixture(autouse=True)
def _fresh_cache() -> object:
    recovery_capacity.clear_recovery_usage_cache()
    yield
    recovery_capacity.clear_recovery_usage_cache()


def _window(qtbot: Any, tmp_path: Path, **settings: Any) -> tuple[MainWindow, Path, Path]:
    """A desktop on a library of one song with a Review proposal, its recovery folder counted
    (3 backups, a file-count limit far away)."""

    from mutagen.id3 import ID3, TIT2, TPE1
    from tests.ui.test_main_window import _seed_review_candidate

    library = tmp_path / "library"
    song = library / "incoming" / "song.mp3"
    song.parent.mkdir(parents=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old title"]))
    tags.add(TPE1(encoding=3, text=["Old artist"]))
    tags.save(song, v2_version=3)
    song.write_bytes(song.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
        session.commit()
    _seed_review_candidate(
        factory, song, title="Reviewed title", artist="Reviewed artist", album="Reviewed album"
    )
    backups = _backups(tmp_path / "backups", 3)
    window = MainWindow(
        factory,
        user_settings=UserSettings(
            backup_directory=str(backups),
            recovery_limit_mode="file_count",
            recovery_max_file_count=100,
            recovery_usage_check="background_refresh",
            **settings,
        ),
    )
    qtbot.addWidget(window)
    status = window.settings_controls.backup_usage_status
    qtbot.waitUntil(lambda: status.text().startswith("3 files ·"), timeout=_WAIT_MS)
    assert _reservations(backups) == []
    return window, song, backups


def _held_files(backups: Path) -> int:
    return sum(files for _order, files, _bytes in _reservations(backups))


# ---- the rename ---------------------------------------------------------------------------------


def test_a_declined_rename_preview_gives_its_room_back(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, song, backups = _window(qtbot, tmp_path, naming_template="{artist} - {title}.mp3")
    before = song.read_bytes()
    controller = window.filename_rename_controller
    asked: list[int] = []

    def declined(*_args: Any, **_kwargs: Any) -> bool:
        asked.append(_held_files(backups))  # the preview holds the rename's room meanwhile
        return False

    monkeypatch.setattr(rename_module, "confirm_write", declined)
    controller._rename((song,), "Library")
    qtbot.waitUntil(
        lambda: controller.preflight_job.thread is None and bool(asked), timeout=_WAIT_MS
    )

    assert asked == [1]
    assert song.exists() and song.read_bytes() == before
    assert _reservations(backups) == []


def test_closing_the_window_during_a_rename_preview_gives_its_room_back(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, song, backups = _window(qtbot, tmp_path, naming_template="{artist} - {title}.mp3")
    controller = window.filename_rename_controller
    entered, release = threading.Event(), threading.Event()
    preview = FilenameRenameService.preview

    def held_preview(self: Any, *args: Any, **kwargs: Any) -> Any:
        entered.set()
        assert release.wait(_WAIT_MS / 1000)
        return preview(self, *args, **kwargs)

    monkeypatch.setattr(FilenameRenameService, "preview", held_preview)
    monkeypatch.setattr(rename_module, "confirm_write", lambda *_args, **_kwargs: True)
    controller._rename((song,), "Library")
    assert entered.wait(_WAIT_MS / 1000)
    controller.shutdown()  # the window closes while the preview reads the files
    release.set()
    qtbot.waitUntil(lambda: controller.preflight_job.thread is None, timeout=_WAIT_MS)

    # The check that reserved after the close gave its room back at once.
    assert _reservations(backups) == []


@pytest.mark.parametrize("backed_up", [False, True])
def test_a_rename_that_stops_keeps_its_room_only_once_it_backs_up(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, backed_up: bool
) -> None:
    window, song, backups = _window(qtbot, tmp_path, naming_template="{artist} - {title}.mp3")
    before = song.read_bytes()
    controller = window.filename_rename_controller
    step = "_move_member" if backed_up else "_preflight_current"

    def stop(_self: Any, *_args: Any, **_kwargs: Any) -> None:
        raise FilenameRenameError("a synthetic refusal")

    monkeypatch.setattr(FilenameRenameService, step, stop)
    monkeypatch.setattr(rename_module, "confirm_write", lambda *_args, **_kwargs: True)
    warned: list[str] = []
    monkeypatch.setattr(
        window, "_show_operation_warning", lambda title, _text, *_args: warned.append(title)
    )
    controller._rename((song,), "Library")
    qtbot.waitUntil(
        lambda: bool(warned) and controller.mutation_job.thread is None, timeout=_WAIT_MS
    )

    assert warned == ["Filename transaction failed"]
    assert song.read_bytes() == before
    assert _held_files(backups) == (1 if backed_up else 0)


# ---- a cover ------------------------------------------------------------------------------------


def _choose_cover(window: MainWindow) -> None:
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)
    candidate_id = window.review_selection.candidate_id
    assert candidate_id is not None
    image = CoverArtImage(
        image_id=77,
        image_url="https://coverartarchive.org/release/test/front",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    selected = ArtworkCandidate(image=image, thumbnail=None)
    window._artwork_discovery = ArtworkDiscovery(
        release=None, candidates=(selected,), context_id=candidate_id
    )
    window.review_selection.artwork_candidate = selected
    window.review_selection.artwork_payload = ArtworkImageBytes(
        url=image.image_url,
        content_type="image/png",
        data=_ONE_PIXEL_PNG,
        width=1,
        height=1,
        final_url=image.image_url,
    )
    window.review_selection.artwork_provenance = ArtworkProvenance(
        provider_key=image.provider_key,
        provider_name=image.provider_name,
        candidate_id=str(image.image_id),
        context_id=candidate_id,
        expected_url=image.image_url,
        final_url=image.image_url,
        payload_sha256=hashlib.sha256(_ONE_PIXEL_PNG).hexdigest(),
    )


def test_a_declined_cover_preview_gives_both_of_its_rooms_back(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, song, backups = _window(
        qtbot, tmp_path, embed_artwork=True, confirm_artwork_replacement=True
    )
    before = song.read_bytes()
    _choose_cover(window)
    held: list[int] = []

    def declined(*_args: Any) -> QMessageBox.StandardButton:
        held.append(_held_files(backups))
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", declined)
    controller = window.artwork_apply_controller
    controller.begin_artwork_embed()
    qtbot.waitUntil(
        lambda: controller.preflight_job.thread is None and bool(held), timeout=_WAIT_MS
    )

    # At the question the chosen scope's room is held (the other one went back at once).
    assert held == [1]
    assert "cancelled" in window.review_page.cover_art_metadata_status.text()
    assert song.read_bytes() == before
    assert _reservations(backups) == []


def _embed(qtbot: Any, window: MainWindow, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Run one confirmed cover write to its end; the warnings it showed."""

    warned: list[str] = []
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(
        window, "_show_operation_warning", lambda title, _text, *_args: warned.append(title)
    )
    controller = window.artwork_apply_controller
    ended: list[bool] = []
    end = controller._end_write_reservation

    def ending(**options: Any) -> None:
        end(**options)
        ended.append(True)

    monkeypatch.setattr(controller, "_end_write_reservation", ending)
    controller.begin_artwork_embed()
    qtbot.waitUntil(
        lambda: bool(ended) and controller.mutation_job.thread is None, timeout=_WAIT_MS
    )
    return warned


@pytest.mark.parametrize(("strategy", "kept"), [("full_file", 1), ("database_history", 0)])
def test_a_committed_cover_keeps_its_room_while_its_backup_stays(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, strategy: str, kept: int
) -> None:
    from mutagen.id3 import ID3

    window, song, backups = _window(
        qtbot,
        tmp_path,
        embed_artwork=True,
        confirm_artwork_replacement=True,
        backup_strategy=strategy,
    )
    _choose_cover(window)
    _embed(qtbot, window, monkeypatch)
    assert ID3(song).getall("APIC")[0].data == _ONE_PIXEL_PNG
    assert _held_files(backups) == kept


@pytest.mark.parametrize("wrote", [False, True])
def test_a_failed_cover_keeps_its_room_only_once_it_began_writing(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wrote: bool
) -> None:
    window, song, backups = _window(
        qtbot, tmp_path, embed_artwork=True, confirm_artwork_replacement=True
    )
    before = song.read_bytes()
    _choose_cover(window)

    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise ArtworkMutationError("a synthetic refusal")

    if wrote:
        monkeypatch.setattr(
            window.artwork_apply_controller, "_execute_authorized_artwork_cohort", refuse
        )
    else:
        monkeypatch.setattr(artwork_module, "require_reviewer_artwork_file_unchanged", refuse)
    _embed(qtbot, window, monkeypatch)
    assert song.read_bytes() == before
    assert _held_files(backups) == (1 if wrote else 0)


def test_a_cover_write_that_left_tracks_out_keeps_its_room(qtbot: Any, tmp_path: Path) -> None:
    window, _song, backups = _window(qtbot, tmp_path)
    controller = window.artwork_apply_controller
    for partial, kept in ((False, 0), (True, 1)):
        reservation = controller._begin_preview_reservation()
        spelled = window.backup_controls.configured_spelling(backups)
        assessment = window.backup_controls.assess_recovery_capacity(
            backups,
            planned_file_count=1,
            planned_bytes=10,
            on_reserved=reservation.holder(spelled, "album"),
        )
        assert assessment.allowed and _held_files(backups) == 1
        controller._hand_reservation_to_write(reservation, retain_backup=False)
        controller._drop_preview_reservation()  # the preview's end never takes the write's room
        assert _held_files(backups) == 1
        controller._end_write_reservation(committed=True, partial=partial)
        assert _held_files(backups) == kept


def test_closing_the_window_during_a_cover_preview_gives_its_room_back(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _song, backups = _window(
        qtbot, tmp_path, embed_artwork=True, confirm_artwork_replacement=True
    )
    _choose_cover(window)
    controller = window.artwork_apply_controller
    entered, release = threading.Event(), threading.Event()
    resolve = controller.resolve_artwork_cohort

    def held(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        assert release.wait(_WAIT_MS / 1000)
        return resolve(*args, **kwargs)

    monkeypatch.setattr(controller, "resolve_artwork_cohort", held)
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.No)
    controller.begin_artwork_embed()
    assert entered.wait(_WAIT_MS / 1000)
    controller.shutdown()
    release.set()
    qtbot.waitUntil(lambda: controller.preflight_job.thread is None, timeout=_WAIT_MS)
    assert _reservations(backups) == []


@pytest.mark.parametrize("wrote", [False, True])
def test_a_bundled_cover_that_stops_keeps_its_room_only_once_it_began_writing(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wrote: bool
) -> None:
    """The cover of a confirmed metadata Apply: its check is in its own write."""

    window, song, backups = _window(qtbot, tmp_path, embed_artwork=True)
    _choose_cover(window)
    selection = window.review_selection
    assert selection.candidate_id is not None
    assert selection.artwork_payload is not None and selection.artwork_provenance is not None
    window._pending_bundled_artwork = BundledArtworkApply(
        source_path=song,
        cohort=AlbumArtworkCohort(
            "Reviewed album", "Reviewed artist", (song,), candidate_id=selection.candidate_id
        ),
        payload=selection.artwork_payload,
        provenance=selection.artwork_provenance,
        candidate_id=selection.candidate_id,
        backup_directory=backups,
        confirmed_sources=(song,),
    )
    window._pending_bundled_artwork_source = song
    controller = window.artwork_apply_controller

    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise ArtworkMutationError("a synthetic refusal")

    if wrote:
        monkeypatch.setattr(controller, "_execute_authorized_artwork_cohort", refuse)
        monkeypatch.setattr(
            artwork_module.ArtworkAuthorizationRepository, "authorize", lambda *_a, **_k: None
        )
        monkeypatch.setattr(
            artwork_module.ArtworkExecutionSnapshotRepository, "bind", lambda *_a, **_k: None
        )
    else:
        monkeypatch.setattr(artwork_module.ArtworkAuthorizationRepository, "authorize", refuse)
    monkeypatch.setattr(window, "_show_operation_warning", lambda *_args: None)
    ended: list[bool] = []
    end = controller._end_write_reservation

    def ending(**options: Any) -> None:
        end(**options)
        ended.append(True)

    monkeypatch.setattr(controller, "_end_write_reservation", ending)
    controller.start_bundled_artwork_apply()
    qtbot.waitUntil(
        lambda: bool(ended) and controller.mutation_job.thread is None, timeout=_WAIT_MS
    )
    assert _held_files(backups) == (1 if wrote else 0)


# ---- one duplicate ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ending", "kept"), [("refused", 0), ("failed_after_its_copy", 1), ("moved", 1)]
)
def test_one_duplicates_removal_keeps_its_room_only_with_its_copy(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ending: str, kept: int
) -> None:
    window, _song, backups = _window(qtbot, tmp_path)
    window.lazy_pages.ensure(Workspace.DUPLICATES)
    controller = window.look_alikes_controller
    copy = tmp_path / "Copies" / "a copy.mp3"
    copy.parent.mkdir(parents=True)
    copy.write_bytes(b"c" * 10)

    class _Recycle:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def recycle(self, *, path: Path, journal: Any, **_kwargs: Any) -> DuplicateRecycleReceipt:
            if ending == "refused":
                raise OSError("a synthetic refusal before any copy")
            journal.copy_recorded = True
            if ending == "failed_after_its_copy":
                raise OSError("a synthetic failure after the copy was recorded")
            return DuplicateRecycleReceipt(
                path=path,
                size_bytes=10,
                remaining_group_members=1,
                destination="managed_recovery",
                recovery_path=backups / "moved" / path.name,
            )

    class _FreshJournal(_Journal):
        copy_recorded = False

    monkeypatch.setattr(look_alikes_module, "DuplicateRecycleService", _Recycle)
    monkeypatch.setattr(look_alikes_module, "RemovalJournal", _FreshJournal)
    monkeypatch.setattr(controller, "_selected_duplicate_member_path", lambda: copy)
    monkeypatch.setattr(
        controller,
        "_selected_duplicate_group",
        lambda: SimpleNamespace(fingerprint_digest="a" * 64),
    )
    monkeypatch.setattr(window.backup_controls, "ensure_removal_location", lambda _paths: True)
    monkeypatch.setattr(controller, "_removal_destination", lambda _path: "managed_recovery")
    monkeypatch.setattr(
        controller, "_show_removal_preview", lambda _t, _m, confirmed, _declined: confirmed()
    )
    monkeypatch.setattr(window, "_show_operation_warning", lambda *_args, **_kwargs: None)
    ended: list[bool] = []
    finish = controller._finish_duplicate_recycle_thread

    def finishing() -> Any:
        ended.append(True)
        return finish()

    monkeypatch.setattr(controller, "_finish_duplicate_recycle_thread", finishing)
    controller._recycle_selected_duplicate_member()
    qtbot.waitUntil(lambda: bool(ended), timeout=_WAIT_MS)
    assert _held_files(backups) == kept


# ---- Auto Deduplicate ---------------------------------------------------------------------------


class _StopAfterFirstGroup(ScanCancellationToken):
    """The run's Pause, asked while the first group is removed: it holds before the second."""

    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def checkpoint(self) -> bool:
        self.calls += 1
        return self.calls > 1


class _Journal:
    copy_recorded = True

    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        pass

    def complete(self, _receipt: Any) -> None:
        pass

    def fail(self, _message: str) -> None:
        pass


def test_auto_deduplicate_keeps_only_the_room_of_the_copies_it_moved(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _song, backups = _window(qtbot, tmp_path)
    window.lazy_pages.ensure(Workspace.DUPLICATES)
    plans = []
    for letter in "abc":
        copy = tmp_path / "Copies" / f"{letter} copy.mp3"
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(b"c" * 10)
        plans.append(
            AutoDeduplicateGroupPlan(
                fingerprint_digest=letter * 64,
                keep_path=tmp_path / "Main" / f"{letter} keep.mp3",
                keep_score=3,
                remove_paths=(copy,),
                tied_choice=False,
            )
        )
    moved: list[Path] = []

    class _Recycle:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def recycle(self, *, path: Path, **_kwargs: Any) -> DuplicateRecycleReceipt:
            moved.append(path)
            return DuplicateRecycleReceipt(
                path=path,
                size_bytes=10,
                remaining_group_members=1,
                destination="managed_recovery",
                recovery_path=backups / "moved" / path.name,
            )

    stop = _StopAfterFirstGroup()
    monkeypatch.setattr(look_alikes_module, "ScanCancellationToken", lambda: stop)
    monkeypatch.setattr(look_alikes_module, "DuplicateRecycleService", _Recycle)
    monkeypatch.setattr(look_alikes_module, "RemovalJournal", _Journal)
    controller = window.look_alikes_controller
    controller._start_auto_deduplicate(
        tuple(plans), {plan.remove_paths[0]: "managed_recovery" for plan in plans}
    )
    qtbot.waitUntil(lambda: controller.dedupe_job.thread is None, timeout=_WAIT_MS)

    assert moved == [plans[0].remove_paths[0]]
    # The check reserved three copies; the run moved one: only its copy stays counted.
    assert _held_files(backups) == 1


def test_auto_deduplicate_counts_the_copy_of_a_removal_that_failed_after_vacating(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The source is gone and its copy is in recovery when the removal fails: it stays counted."""

    window, _song, backups = _window(qtbot, tmp_path)
    window.lazy_pages.ensure(Workspace.DUPLICATES)
    copy = tmp_path / "Copies" / "a copy.mp3"
    copy.parent.mkdir(parents=True)
    copy.write_bytes(b"c" * 10)
    plan = AutoDeduplicateGroupPlan(
        fingerprint_digest="a" * 64,
        keep_path=tmp_path / "Main" / "a keep.mp3",
        keep_score=3,
        remove_paths=(copy,),
        tied_choice=False,
    )

    class _Recycle:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def recycle(self, *, path: Path, **_kwargs: Any) -> DuplicateRecycleReceipt:
            path.unlink()
            raise OSError("a synthetic failure after the source left its name")

    monkeypatch.setattr(look_alikes_module, "DuplicateRecycleService", _Recycle)
    monkeypatch.setattr(look_alikes_module, "RemovalJournal", _Journal)
    monkeypatch.setattr(window, "_show_operation_warning", lambda *_args, **_kwargs: None)
    controller = window.look_alikes_controller
    controller._start_auto_deduplicate((plan,), {copy: "managed_recovery"})
    qtbot.waitUntil(lambda: controller.dedupe_job.thread is None, timeout=_WAIT_MS)

    assert not copy.exists()
    reserved = _reservations(backups)
    assert [(files, size) for _order, files, size in reserved] == [(1, 10)]
