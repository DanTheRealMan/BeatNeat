"""0.9.7: the recovery folder's figures are kept across restarts (``application/recovery_ledger``).

The first write preview after a server start waited for a whole count of the recovery folder
(about 107 s on a NAS folder of about 176,000 files): the figures lived only in each program's
memory. Now a program keeps them in the database, with when and how they were counted, and keeps
them up to date from its own writes into and out of the folder. These tests use a synthetic
folder and a temporary database, and they count walks (they never time them):

* a restart with stored figures answers at once while the folder is counted again behind it;
* near a limit the check waits for that count and says so ("Counting the recovery folder: ...");
* an allowed write's room is stored before it starts, so a later start counts it;
* the count after a start corrects figures that drifted (files added by hand);
* stored figures never answer as fresh ones, and never past what the rules allow (a write let
  through uncounted, a newer count of another program, a restored database, a removal).

Review fixes (the tests beside a real writer lease are in
``test_v097_recovery_figures_beside_the_lease.py``):

* a clock that went back never lets a count from before the step answer again;
* a write that cannot be counted starts only once the mark saying so is stored, and figures read
  only from the store are dropped once the store stops counting;
* large writes hold room for the next ones up to the headroom (not at most 1 GiB).
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

import beatneat.application.recovery_capacity as recovery_capacity
import beatneat.application.recovery_ledger as recovery_ledger
import beatneat.filesystem.path_identity as path_identity
from beatneat.application.recovery_capacity import (
    RecoveryCapacityError,
    _DiskSpace,
    assess_recovery_capacity,
    assess_recovery_capacity_for,
    clear_recovery_usage_cache,
    count_recovery_removal,
    recovery_root_key,
    recovery_usage_state,
    recovery_wait_status,
    recovery_walk_in_flight,
    release_recovery_reservation,
    reserve_recovery_space,
    warm_recovery_usage,
)
from beatneat.application.recovery_ledger import (
    CountedFigures,
    HeldRoom,
    LedgerUpdate,
    RecoveryLedger,
    flush_recovery_ledger,
    ledger_key,
    stop_using_recovery_ledger,
    use_recovery_ledger,
)
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.models import AppSettingModel

_WAIT = 10.0
_FILES = 40
# A stored reservation holds room beyond itself for this many more writes like it (at most the
# check's headroom share of each limit: ``_settings``, 10 % of 10,000 files and of 1 GiB).
_MORE = recovery_capacity._HELD_CREDIT_WRITES


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    clear_recovery_usage_cache()
    monkeypatch.setattr(path_identity, "mapped_drive_roots", lambda: ())
    yield
    deadline = time.monotonic() + _WAIT
    while time.monotonic() < deadline:
        with recovery_capacity._USAGE_CACHE_LOCK:
            if not recovery_capacity._WALKS_IN_FLIGHT:
                break
        time.sleep(0.02)
    stop_using_recovery_ledger(_WAIT)
    clear_recovery_usage_cache()


@pytest.fixture
def factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "library.sqlite3"))


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "recovery"
    for index in range(_FILES):
        operation = folder / f"operation-{index // 10}"
        operation.mkdir(parents=True, exist_ok=True)
        (operation / f"backup-{index}.mp3").write_bytes(b"x" * 100)
    return folder


def _settings(root: Path, *, maximum_files: int = 10_000) -> UserSettings:
    return UserSettings.model_validate(
        {
            "backup_directory": str(root),
            "recovery_limit_mode": "both",
            "recovery_max_file_count": maximum_files,
            "recovery_max_bytes": 1024**3,
            "recovery_usage_check": "background_refresh",
            "recovery_usage_headroom_percent": 10,
        }
    )


def _preview(root: Path, settings: UserSettings, *, files: int = 1) -> Any:
    """The automation server's preview check (``AutomationService._recovery_capacity``)."""

    service = SimpleNamespace(_settings=lambda: settings)
    return AutomationService._recovery_capacity(
        service,  # type: ignore[arg-type]
        root,
        planned_file_count=files,
        planned_bytes=files * 100,
        reserve=False,
    )


def _write_check(root: Path, settings: UserSettings, *, files: int = 1, **options: Any) -> Any:
    """The server's check of one write (it reserves the write's room)."""

    return assess_recovery_capacity_for(
        settings, root, planned_file_count=files, planned_bytes=files * 100, **options
    )


def _restart(factory: SessionFactory, *, by: str = "server") -> RecoveryLedger:
    """What a new program has: no figures in memory, and a ledger of its own."""

    assert flush_recovery_ledger(_WAIT)
    stop_using_recovery_ledger(_WAIT)
    clear_recovery_usage_cache()
    return use_recovery_ledger(factory, by=by)


def _document(factory: SessionFactory, root: Path) -> dict[str, Any]:
    with factory() as session:
        value = session.scalar(
            select(AppSettingModel.value).where(
                AppSettingModel.key == ledger_key(recovery_root_key(root))
            )
        )
    assert value is not None
    document: dict[str, Any] = json.loads(value)
    return document


class _HeldWalks:
    """Every walk counts itself, reports 3 folders and 120 files, then holds until ``hold``."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.count = 0
        self.hold = threading.Event()
        self.started = threading.Event()
        real = recovery_capacity.walk_here

        def walk(
            root: Path,
            cancelled: Callable[[], bool] | None,
            progress: Callable[[int], None] | None = None,
            *,
            counts: Callable[[int, int | None], None] | None = None,
            threads: int | None = None,
        ) -> tuple[int, int]:
            self.count += 1
            if counts is not None:
                counts(3, 120)
            self.started.set()
            assert self.hold.wait(_WAIT)
            return real(root, cancelled, progress, counts=counts, threads=threads)

        monkeypatch.setattr(recovery_capacity, "walk_here", walk)


def test_a_restart_with_stored_figures_answers_without_waiting_for_a_count(
    factory: SessionFactory, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_recovery_ledger(factory, by="server")
    settings = _settings(root)
    assert _write_check(root, settings, files=0).allowed  # the earlier program's count
    _restart(factory)
    walks = _HeldWalks(monkeypatch)

    started = time.monotonic()
    assessment = _preview(root, settings)

    assert assessment.allowed
    assert assessment.current_file_count == _FILES  # the stored count
    assert not walks.hold.is_set()  # it answered while the recount was held
    assert time.monotonic() - started < _WAIT / 2
    (state,) = recovery_usage_state(root)
    assert state["stored"] is True
    # The stored figures are counted again behind the answer, and that count replaces them.
    assert walks.started.wait(_WAIT)
    walks.hold.set()
    _wait_for(lambda: not recovery_walk_in_flight(root))
    (state,) = recovery_usage_state(root)
    assert state["stored"] is False
    assert state["file_count"] == _FILES


def test_without_a_ledger_a_restart_counts_first(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The figures of a program that keeps no ledger are gone with it, as before."""

    settings = _settings(root)
    assert _write_check(root, settings, files=0).allowed
    clear_recovery_usage_cache()
    walks = _HeldWalks(monkeypatch)
    walks.hold.set()

    assert _preview(root, settings).allowed
    assert walks.count == 1


def test_near_the_limit_the_check_waits_for_a_count_and_says_so(
    factory: SessionFactory, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_recovery_ledger(factory, by="server")
    near = _settings(root, maximum_files=_FILES + 2)  # 40 + 1 of 42: inside the 10 % headroom
    assert _write_check(root, _settings(root), files=0).allowed
    _restart(factory)
    walks = _HeldWalks(monkeypatch)
    answers: list[Any] = []
    thread = threading.Thread(target=lambda: answers.append(_preview(root, near)), daemon=True)
    thread.start()

    assert walks.started.wait(_WAIT)
    _wait_for(lambda: recovery_wait_status(root) is not None)
    assert not answers  # it waits for the count
    assert recovery_wait_status(root) == "Counting the recovery folder: 120 files so far"
    (state,) = recovery_usage_state(root)
    assert state["waiting_checks"] == 1
    assert state["status"] == "Counting the recovery folder: 120 files so far"

    walks.hold.set()
    thread.join(_WAIT)
    (assessment,) = answers
    assert assessment.allowed
    assert assessment.current_file_count == _FILES
    assert recovery_wait_status(root) is None


def test_stored_figures_never_let_a_write_past_a_limit(
    factory: SessionFactory, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A write the stored figures would allow, but which the folder's own count refuses (files
    added by hand meanwhile), is refused: near a limit only a count decides."""

    use_recovery_ledger(factory, by="server")
    assert _write_check(root, _settings(root), files=0).allowed
    _restart(factory)
    extra = root / "added-by-hand"
    extra.mkdir()
    for index in range(5):
        (extra / f"copy-{index}.mp3").write_bytes(b"y")
    limit = _settings(root, maximum_files=_FILES + 4)  # stored: 40 + 1 fits; counted: 45 + 1 not

    assessment = _write_check(root, limit, files=1)

    assert not assessment.allowed
    assert assessment.current_file_count == _FILES + 5


def test_an_allowed_writes_room_is_stored_before_the_write_starts(
    factory: SessionFactory, root: Path
) -> None:
    ledger = use_recovery_ledger(factory, by="server")
    settings = _settings(root)
    orders: list[int] = []

    assert _write_check(root, settings, files=3, on_reserved=orders.append).allowed

    # Stored at once (no background write waited for), with room for the next writes like it
    # (they need no write of their own): the next program counts it.
    held = _document(factory, root)["programs"][ledger.token]
    assert (held["files"], held["bytes"]) == (3 + 3 * _MORE, 300 + 300 * _MORE)
    _restart(factory)  # the program closed: it gave back the room held beyond its write
    assessment = _preview(root, settings)
    assert assessment.current_file_count == _FILES
    (state,) = recovery_usage_state(root)
    assert state["other_programs"] == {"files": 3, "bytes": 300}
    assert state["reserved_files"] == 3


def test_writes_within_the_stored_room_need_no_write_of_their_own(
    factory: SessionFactory, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = use_recovery_ledger(factory, by="server")
    settings = _settings(root)
    stores: list[bool] = []
    real = RecoveryLedger.write

    def write(self: RecoveryLedger, update: LedgerUpdate, *, wait: bool) -> bool:
        stores.append(wait)
        return real(self, update, wait=wait)

    monkeypatch.setattr(RecoveryLedger, "write", write)
    for _write in range(1 + _MORE):
        assert _write_check(root, settings, files=1).allowed
    assert stores.count(True) == 1  # the first write's room holds the next ones

    assert _write_check(root, settings, files=1).allowed  # one more than it holds
    assert stores.count(True) == 2
    # Within the minute of the room before: the writes keep coming, so it holds four times more.
    more = _MORE * recovery_capacity._HELD_CREDIT_GROWTH
    held = _document(factory, root)["programs"][ledger.token]
    assert held["files"] == 2 + _MORE + more
    for _write in range(more):
        assert _write_check(root, settings, files=1).allowed
    assert stores.count(True) == 2
    # Review fix (round 3): it grows once, never again (a fast burst rebuilt a large held room).
    assert _write_check(root, settings, files=1).allowed
    assert stores.count(True) == 3
    held = _document(factory, root)["programs"][ledger.token]
    assert held["files"] == 3 + _MORE + 2 * more


def test_room_given_back_keeps_the_room_held_beyond_it(
    factory: SessionFactory, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The re-check before a confirmed write gives back its preflight's room: the update that
    stores that keeps the room held beyond it, so the re-check needs no write of its own."""

    use_recovery_ledger(factory, by="server")
    settings = _settings(root)
    orders: list[int] = []
    assert _write_check(root, settings, files=2, on_reserved=orders.append).allowed
    stores: list[bool] = []
    real = RecoveryLedger.write

    def write(self: RecoveryLedger, update: LedgerUpdate, *, wait: bool) -> bool:
        stores.append(wait)
        return real(self, update, wait=wait)

    monkeypatch.setattr(RecoveryLedger, "write", write)
    assert release_recovery_reservation(root, orders[0])
    assert _write_check(root, settings, files=2).allowed

    assert stores == [False]  # the release, stored soon; the re-check stored nothing
    assert flush_recovery_ledger(_WAIT)
    assert _document(factory, root)["programs"]


def test_a_program_that_closes_gives_back_the_room_held_beyond_its_writes(
    factory: SessionFactory, root: Path
) -> None:
    ledger = use_recovery_ledger(factory, by="server")
    assert _write_check(root, _settings(root), files=3).allowed
    assert _document(factory, root)["programs"][ledger.token]["files"] == 3 + 3 * _MORE

    assert stop_using_recovery_ledger(_WAIT)

    held = _document(factory, root)["programs"][ledger.token]
    assert (held["files"], held["bytes"]) == (3, 300)


def test_room_given_back_is_stored_soon(factory: SessionFactory, root: Path) -> None:
    ledger = use_recovery_ledger(factory, by="server")
    orders: list[int] = []
    assert _write_check(root, _settings(root), files=2, on_reserved=orders.append).allowed
    (order,) = orders

    assert release_recovery_reservation(root, order)
    assert flush_recovery_ledger(_WAIT)

    # Only the room held beyond it stays, for a minute (the next write is near).
    held = _document(factory, root)["programs"][ledger.token]
    assert (held["files"], held["bytes"]) == (2 * _MORE, 200 * _MORE)
    assert held["last_at"] <= time.time() + recovery_capacity._HELD_CREDIT_SECONDS


def test_the_count_after_a_start_corrects_figures_that_drifted(
    factory: SessionFactory, root: Path
) -> None:
    use_recovery_ledger(factory, by="server")
    assert _write_check(root, _settings(root), files=0).allowed
    _restart(factory)
    (root / "operation-0" / "by-hand.mp3").write_bytes(b"z" * 10)

    warmed = warm_recovery_usage(root, refresh_seconds=900.0)

    assert warmed["status"] == "started"
    assert warmed["reason"] == "stored"  # stored figures are counted again whatever their age
    _wait_for(lambda: not recovery_walk_in_flight(root))
    assert flush_recovery_ledger(_WAIT)
    counted = _document(factory, root)["counted"]
    assert (counted["files"], counted["bytes"]) == (_FILES + 1, _FILES * 100 + 10)
    assert counted["by"] == "server"


def test_a_write_let_through_uncounted_stops_the_stored_figures(
    factory: SessionFactory, root: Path
) -> None:
    """With the limits off the window lets a write through without counting it: the stored
    count before it is never read again (a later program counts the folder first)."""

    ledger = use_recovery_ledger(factory, by="window")
    assert _write_check(root, _settings(root), files=0).allowed
    assert flush_recovery_ledger(_WAIT)
    assert ledger.read(recovery_root_key(root)) is not None

    off = _settings(root).model_copy(update={"recovery_limit_mode": "disabled"})
    assert _write_check(root, off, files=1, answer_from_figures=True).allowed

    assert ledger.read(recovery_root_key(root)) is None
    # Its own count in memory (older than that write) is not stored as counted again either.
    assert _write_check(root, _settings(root), files=1).allowed
    assert flush_recovery_ledger(_WAIT)
    assert ledger.read(recovery_root_key(root)) is None


def test_a_newer_count_of_another_program_replaces_this_programs(
    factory: SessionFactory, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recovery_capacity, "_SYNC_SECONDS", 0.0)  # read at every check
    use_recovery_ledger(factory, by="server")
    settings = _settings(root)
    assert _write_check(root, settings, files=0).allowed
    assert flush_recovery_ledger(_WAIT)
    key = recovery_root_key(root)
    window = RecoveryLedger(factory, by="window")
    now = time.time()
    window.write(
        LedgerUpdate(
            key,
            CountedFigures(now - 0.2, now - 0.1, _FILES + 7, _FILES * 100 + 700, "window"),
            HeldRoom(2, 200, now - 0.05, now - 0.05),
            window.next_seq(),
            window.token,
        ),
        wait=True,
    )

    assessment = _write_check(root, settings, files=1)

    assert assessment.current_file_count == _FILES + 7  # the window's newer count
    (state,) = recovery_usage_state(root)
    assert state["other_programs"] == {"files": 2, "bytes": 200}
    assert state["stored"] is False  # a count, not figures read at a start


def test_figures_of_another_database_file_are_not_read(
    factory: SessionFactory, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A restored (or compacted, or moved) database is another file: its stored figures are older
    than the folder."""

    use_recovery_ledger(factory, by="server")
    assert _write_check(root, _settings(root), files=0).allowed
    assert flush_recovery_ledger(_WAIT)
    stop_using_recovery_ledger(_WAIT)
    monkeypatch.setattr(recovery_ledger, "_database_identity", lambda _factory: [7, 7])

    ledger = use_recovery_ledger(factory, by="server")

    assert ledger.read(recovery_root_key(root)) is None


def test_figures_stored_in_the_future_are_not_read(factory: SessionFactory, root: Path) -> None:
    """The clock went back since they were stored: their age cannot be told."""

    ledger = use_recovery_ledger(factory, by="server")
    assert _write_check(root, _settings(root), files=0).allowed
    assert flush_recovery_ledger(_WAIT)
    key = recovery_root_key(root)
    assert ledger.read(key) is not None

    assert ledger.read(key, now=time.time() - 60.0) is None


def test_a_removal_lowers_only_a_count_that_ended_before_it(
    factory: SessionFactory, root: Path
) -> None:
    use_recovery_ledger(factory, by="server")
    assert _write_check(root, _settings(root), files=0).allowed
    assert flush_recovery_ledger(_WAIT)
    counted = _document(factory, root)["counted"]

    # A removal that began while that count ran may be in it already: left as it is.
    count_recovery_removal(root, 10, 1000, started_wall=counted["finished_at"] - 0.001)
    assert flush_recovery_ledger(_WAIT)
    assert _document(factory, root)["counted"]["files"] == _FILES
    # One that began after it ended is counted out.
    count_recovery_removal(root, 10, 1000, started_wall=counted["finished_at"] + 0.001)
    assert flush_recovery_ledger(_WAIT)
    lowered = _document(factory, root)["counted"]
    assert (lowered["files"], lowered["bytes"]) == (_FILES - 10, _FILES * 100 - 1000)


def test_a_folder_at_a_drive_root_is_never_lowered(factory: SessionFactory) -> None:
    """A network share's own recycle bin may keep removed files inside a share's root."""

    ledger = use_recovery_ledger(factory, by="server")
    drive = Path(Path.cwd().anchor)
    count_recovery_removal(drive, 10, 1000, started_wall=time.time())
    assert flush_recovery_ledger(_WAIT)

    assert ledger.read(recovery_root_key(drive)) is None


def test_forgetting_the_figures_keeps_the_room_stored_before(
    factory: SessionFactory, root: Path
) -> None:
    """``clear_recovery_usage_cache`` forgets this program's figures, not the room its writes
    hold: the next check counts that room as another program's until a newer count."""

    use_recovery_ledger(factory, by="server")
    settings = _settings(root)
    assert _write_check(root, settings, files=4, on_reserved=lambda _order: None).allowed

    clear_recovery_usage_cache()
    assessment = _write_check(root, settings, files=1)

    assert assessment.allowed
    (state,) = recovery_usage_state(root)
    assert state["other_programs"] == {"files": 4 + 4 * _MORE, "bytes": 400 + 400 * _MORE}
    assert state["reserved_files"] == 4 + 4 * _MORE + 1


@pytest.mark.parametrize("keeps_parts", [False, True])
def test_a_write_through_the_server_answers_from_figures_as_its_preview_did(
    factory: SessionFactory,
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    keeps_parts: bool,
) -> None:
    """0.9.13 (owner, 2 Jan 2027): the first write after a quiet hour counted the whole folder
    (minutes for one song, with a large folder on a network drive) and said nothing. Its preview had
    answered at once. A write reserves its room, and the count goes on behind it."""

    use_recovery_ledger(factory, by="server")
    settings = _settings(root)
    assert _write_check(root, settings, files=0).allowed
    walks = _HeldWalks(monkeypatch)
    later = time.monotonic() + 2 * 3600.0
    monkeypatch.setattr(recovery_capacity.time, "monotonic", lambda: later)
    reserved: list[int] = []
    service = SimpleNamespace(_settings=lambda: settings)
    options = {"on_reserved": reserved.append} if keeps_parts else {}

    assessment = AutomationService._recovery_capacity(
        service,  # type: ignore[arg-type]
        root,
        planned_file_count=1,
        planned_bytes=100,
        **options,  # type: ignore[arg-type]
    )

    assert assessment.allowed and not walks.hold.is_set()
    assert assessment.current_file_count == _FILES
    assert recovery_usage_state(root)[0]["reserved_files"] >= 1
    assert bool(reserved) is keeps_parts
    monkeypatch.undo()
    walks.hold.set()


def test_a_write_through_the_server_near_a_limit_still_waits_for_a_count(
    factory: SessionFactory, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_recovery_ledger(factory, by="server")
    settings = _settings(root, maximum_files=_FILES + 1)
    assert _write_check(root, settings, files=0).allowed
    _restart(factory)
    walks = _HeldWalks(monkeypatch)
    walks.hold.set()
    service = SimpleNamespace(_settings=lambda: settings)

    refused = AutomationService._recovery_capacity(
        service,  # type: ignore[arg-type]
        root,
        planned_file_count=2,
        planned_bytes=200,
    )

    assert not refused.allowed
    assert walks.count >= 1


def test_a_preview_answers_with_the_limits_off_without_a_count(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    walks = _HeldWalks(monkeypatch)
    off = _settings(root).model_copy(update={"recovery_limit_mode": "disabled"})

    assessment = _preview(root, off)

    assert assessment.allowed
    assert walks.count == 0


def test_a_check_inside_a_rehearsal_stores_nothing(factory: SessionFactory, root: Path) -> None:
    """A dry run (a database rehearsal) writes no media: its checks store no room."""

    from beatneat.db.rehearsal import rehearse

    ledger = use_recovery_ledger(factory, by="server")
    settings = _settings(root)
    assert _write_check(root, settings, files=0).allowed
    assert flush_recovery_ledger(_WAIT)
    engine = factory.kw["bind"]
    with rehearse(engine):
        assert _write_check(root, settings, files=2).allowed

    assert ledger.token not in _document(factory, root)["programs"]


def test_the_server_keeps_the_figures_only_while_it_runs(
    factory: SessionFactory, root: Path
) -> None:
    ledger = use_recovery_ledger(factory, by="server")
    assert recovery_ledger.recovery_ledger() is ledger
    assert use_recovery_ledger(factory, by="server") is ledger  # the same database: kept
    settings = _settings(root)
    assert _write_check(root, settings, files=0).allowed

    assert stop_using_recovery_ledger(_WAIT)
    # Review fix: the closed ledger stays the program's: a write checked while it closes is
    # refused (its room could be stored nowhere), never taken as stored.
    assert recovery_ledger.recovery_ledger() is ledger
    assert ledger.closed
    with pytest.raises(RecoveryCapacityError, match="closing") as refused:
        _write_check(root, settings, files=1)
    assert refused.value.transient
    assert recovery_usage_state(root)[0]["reserved_files"] == 0  # the room was given back
    assert use_recovery_ledger(factory, by="server") is not ledger  # a new start keeps anew


def test_an_unreadable_stored_row_is_no_figures(factory: SessionFactory, root: Path) -> None:
    ledger = use_recovery_ledger(factory, by="server")
    key = recovery_root_key(root)
    with factory.begin() as session:
        session.merge(
            AppSettingModel(
                key=ledger_key(key),
                value="{not json",
                updated_at=datetime.now(UTC),
            )
        )

    assert ledger.read(key) is None
    assert assess_recovery_capacity(
        root,
        mode="file_count",
        maximum_file_count=10_000,
        maximum_bytes=1024**3,
        planned_file_count=0,
        planned_bytes=0,
        usage_cache_seconds=120.0,
    ).allowed
    assert flush_recovery_ledger(_WAIT)
    assert _document(factory, root)["counted"]["files"] == _FILES  # replaced by a count


def _file_count_settings(root: Path, maximum_files: int) -> UserSettings:
    return UserSettings.model_validate(
        {
            "backup_directory": str(root),
            "recovery_limit_mode": "file_count",
            "recovery_max_file_count": maximum_files,
            "recovery_max_bytes": 1024**4,
            "recovery_usage_check": "background_refresh",
            "recovery_usage_headroom_percent": 10,
        }
    )


class _Clock:
    """The wall clock both modules read, set back or forward by ``shift`` seconds."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.shift = 0.0
        monkeypatch.setattr(recovery_ledger, "wall_now", self.now)
        monkeypatch.setattr(recovery_capacity, "_wall_clock", self.now)
        monkeypatch.setattr(recovery_capacity, "_SYNC_SECONDS", 0.0)  # read at every check

    def now(self) -> float:
        return time.time() + self.shift


def _add_files(root: Path, count: int, *, name: str) -> None:
    folder = root / name
    folder.mkdir(parents=True, exist_ok=True)
    for index in range(count):
        (folder / f"backup-{index}.mp3").write_bytes(b"y" * 100)


def test_a_count_from_before_the_clock_went_back_never_answers_again(
    factory: SessionFactory, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review fix: counted 40 files, the clock went back an hour, a write of 55 went through and a
    restart counted 95. Once the clock caught up, the count of 40 answered again and let a write
    of 10 through into a folder of 95 (limit 100). A stored time later than now marks the row:
    no count stored before the step is read again, even once the clock has caught up."""

    clock = _Clock(monkeypatch)
    settings = _file_count_settings(root, 100)
    use_recovery_ledger(factory, by="server")
    assert _write_check(root, settings, files=0).current_file_count == _FILES
    assert flush_recovery_ledger(_WAIT)

    clock.shift = -3600.0
    assert _write_check(root, settings, files=55).allowed
    assert flush_recovery_ledger(_WAIT)
    _add_files(root, 55, name="written-while-behind")
    _restart(factory)  # the row is from the future now: the new program counts
    assert _write_check(root, settings, files=0).current_file_count == _FILES + 55
    _wait_for(lambda: not recovery_walk_in_flight(root))
    assert flush_recovery_ledger(_WAIT)

    clock.shift = 0.0  # the clock has caught up with the stored times
    running = _write_check(root, settings, files=10)
    assert not running.allowed
    assert running.current_file_count == _FILES + 55
    _restart(factory)
    after_restart = _write_check(root, settings, files=10)
    assert not after_restart.allowed
    assert after_restart.current_file_count == _FILES + 55


def test_a_program_that_lives_through_the_step_moves_its_own_times_with_it(
    factory: SessionFactory, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review fix: its own count and room keep their order against what it reads and stores
    later (a jump of the wall clock against the monotonic one); nothing is known stored."""

    clock = _Clock(monkeypatch)
    use_recovery_ledger(factory, by="server")
    settings = _settings(root)
    orders: list[int] = []
    assert _write_check(root, settings, files=2, on_reserved=orders.append).allowed
    key = recovery_root_key(root)
    with recovery_capacity._USAGE_CACHE_LOCK:
        counted = recovery_capacity._USAGE_CACHE[key].started_wall
        held = recovery_capacity._RESERVATION_WALL[orders[0]]

    clock.shift = -3600.0
    assert _preview(root, settings).allowed

    with recovery_capacity._USAGE_CACHE_LOCK:
        assert recovery_capacity._USAGE_CACHE[key].started_wall == pytest.approx(counted - 3600, 1)
        assert recovery_capacity._RESERVATION_WALL[orders[0]] == pytest.approx(held - 3600, 1)
        assert key not in recovery_capacity._STORED_HELD
    # Its next write stores its room again, and the row's count from before the step is gone.
    assert _write_check(root, settings, files=1).allowed
    document = _document(factory, root)
    assert document["counted"] is None
    assert document["not_counted_since"] >= counted


def test_a_write_that_cannot_be_counted_starts_only_once_its_mark_is_stored(
    factory: SessionFactory, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review fix: with every check counting the folder itself, a write's room is stored nowhere,
    so the stored figures must say they stopped counting before it starts. The mark was only
    queued when the database did not answer (and lost when the program ended): now the write is
    refused, as a transient failure."""

    import sqlite3

    use_recovery_ledger(factory, by="server")
    every = _settings(root).model_copy(update={"recovery_usage_check": "walk_every_check"})
    real = RecoveryLedger._store

    def no_answer(self: RecoveryLedger, root: str, **_changes: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(RecoveryLedger, "_store", no_answer)
    with pytest.raises(RecoveryCapacityError, match="did not answer") as refused:
        _write_check(root, every, files=1)
    assert refused.value.transient

    monkeypatch.setattr(RecoveryLedger, "_store", real)
    assert _write_check(root, every, files=1).allowed
    assert _document(factory, root)["not_counted_since"] > 0


def test_figures_read_only_from_the_store_are_dropped_once_it_stops_counting(
    factory: SessionFactory, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review fix: figures this program read at its start, and has not counted itself, stop
    answering once the stored ones can no longer be read (here another program let a write
    through uncounted): the next check waits for a count, as at a start without figures."""

    use_recovery_ledger(factory, by="server")
    settings = _settings(root)
    assert _write_check(root, settings, files=0).allowed
    _restart(factory)
    walks = _HeldWalks(monkeypatch)
    assert _preview(root, settings).current_file_count == _FILES  # the stored figures
    assert walks.started.wait(_WAIT)  # their recount is held
    (state,) = recovery_usage_state(root)
    assert state["stored"] is True

    RecoveryLedger(factory, by="window").not_counted(recovery_root_key(root))
    monkeypatch.setattr(recovery_capacity, "_SYNC_SECONDS", 0.0)  # read at the next check
    answers: list[Any] = []
    thread = threading.Thread(target=lambda: answers.append(_preview(root, settings)), daemon=True)
    thread.start()
    _wait_for(lambda: recovery_wait_status(root) is not None)

    assert not answers  # no figures any more: it waits for the count
    (state,) = recovery_usage_state(root)
    assert state["file_count"] is None
    walks.hold.set()
    thread.join(_WAIT)
    assert answers[0].allowed
    assert answers[0].current_file_count == _FILES


def test_large_writes_hold_room_for_the_next_ones_up_to_the_headroom(
    factory: SessionFactory, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review fix (speed): a write of 200 files of 1 MB stored its room at every sixth check (the
    room held beyond it was at most 1 GiB). It holds 15 more writes like it, four times more
    while they keep coming, up to the check's headroom share of each limit (10 % of 1,000,000
    files and of 1 TiB)."""

    monkeypatch.setattr(
        recovery_capacity, "_disk_usage", lambda _root: _DiskSpace(total=2 * 1024**4, free=1024**4)
    )
    ledger = use_recovery_ledger(factory, by="server")
    large = UserSettings.model_validate(
        {
            "backup_directory": str(root),
            "recovery_limit_mode": "both",
            "recovery_max_file_count": 1_000_000,
            "recovery_max_bytes": 1024**4,
            "recovery_usage_check": "background_refresh",
            "recovery_usage_headroom_percent": 10,
        }
    )
    stores: list[bool] = []
    real = RecoveryLedger.write

    def write(self: RecoveryLedger, update: LedgerUpdate, *, wait: bool) -> bool:
        stores.append(wait)
        return real(self, update, wait=wait)

    monkeypatch.setattr(RecoveryLedger, "write", write)
    size = 200 * 1024**2
    for _write in range(40):
        assert assess_recovery_capacity_for(
            large, root, planned_file_count=200, planned_bytes=size
        ).allowed

    assert stores.count(True) == 2  # the 1st and the 17th
    held = _document(factory, root)["programs"][ledger.token]
    writes = 1 + _MORE + 1 + 4 * _MORE
    assert (held["files"], held["bytes"]) == (200 * writes, size * writes)
    # At most the headroom share of a limit enforced; a reservation made without a check, at most
    # 1,000 files and 1 GiB.
    assert recovery_capacity._credit(200, size, (1_000, None)) == (1_000, size * _MORE)
    assert recovery_capacity._credit(200, size, (None, 10**15), writes=60) == (12_000, size * 60)
    assert recovery_capacity._credit(200, size) == (1_000, 1024**3)


def test_after_its_closing_flush_no_room_is_taken_as_stored(
    factory: SessionFactory,
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Review fix: the closing flush gave back the room held beyond the writes, but a write
    within that room was still taken as stored (nothing stored, nothing marked). It is stored
    again; once the figures are no longer kept, a write is refused, and room counted without a
    check is logged as uncounted."""

    ledger = use_recovery_ledger(factory, by="server")
    settings = _settings(root)
    assert _write_check(root, settings, files=1).allowed
    stores: list[bool] = []
    real = RecoveryLedger.write

    def write(self: RecoveryLedger, update: LedgerUpdate, *, wait: bool) -> bool:
        stores.append(wait)
        return real(self, update, wait=wait)

    monkeypatch.setattr(RecoveryLedger, "write", write)
    assert flush_recovery_ledger(_WAIT, closing=True)
    assert _document(factory, root)["programs"][ledger.token]["files"] == 1

    assert _write_check(root, settings, files=1).allowed
    assert stores[-1:] == [True]  # stored again

    stop_using_recovery_ledger()
    with pytest.raises(RecoveryCapacityError, match="closing"):
        _write_check(root, settings, files=50)
    with caplog.at_level(logging.WARNING, logger="beatneat.application.recovery_ledger"):
        reserve_recovery_space(root, 2, 200)
    assert "uncounted" in caplog.text


def _wait_for(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + _WAIT
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)
