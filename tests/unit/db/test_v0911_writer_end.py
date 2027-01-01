"""0.9.11: a program gives writing back only when nothing of it writes any more, and what was
forgotten is refused, at the database and before it touches a file."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from sqlalchemy import Engine, text

from beatneat.application import exact_files
from beatneat.db.engine import create_database
from beatneat.db.writer_lease import (
    WriterDrainingError,
    WriterLease,
    WriterLeaseUnavailableError,
    writing_has_ended,
)
from beatneat.writing_authority import changing_files, one_job

LONG = 30.0


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = create_database(tmp_path / "library.sqlite3")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE proof_events (song TEXT)"))
    yield engine
    engine.dispose()


@pytest.fixture
def lease(engine: Engine) -> Iterator[WriterLease]:
    lease = WriterLease(engine, kind="desktop app", heartbeat_seconds=3600)
    assert lease.start()
    yield lease
    lease.stop(wait_seconds=0)


@pytest.fixture
def next_program(engine: Engine, tmp_path: Path) -> Iterator[WriterLease]:
    other = create_database(tmp_path / "library.sqlite3")
    lease = WriterLease(other, kind="automation API server", heartbeat_seconds=3600)
    yield lease
    lease.stop(wait_seconds=0)
    other.dispose()


def _journal(engine: Engine, song: str = "one") -> None:
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO proof_events (song) VALUES (:song)"), {"song": song})


def _replace(new: Path, song: Path) -> None:
    known = exact_files.named_content
    exact_files.replace(new, song, current=known(song), incoming=known(new))


class _Job:
    """A job of this program on its own thread. It writes the journal of a file change, then waits
    between two songs or in the file step of one."""

    def __init__(self, engine: Engine, step: Callable[[], None] | None = None) -> None:
        self.reached, self.go_on = threading.Event(), threading.Event()
        self.failed: BaseException | None = None
        self._engine, self._step = engine, step
        self.thread = threading.Thread(target=self._run)
        self.thread.start()
        assert self.reached.wait(LONG)

    def _run(self) -> None:
        with one_job("_Job"):
            try:
                _journal(self._engine)
                if self._step is None:
                    self._wait()
                else:
                    with changing_files():
                        self._wait()
                        self._step()
                _journal(self._engine, "one, done")
            except BaseException as error:
                self.failed = error

    def _wait(self) -> None:
        self.reached.set()
        assert self.go_on.wait(LONG)

    def ends(self) -> BaseException | None:
        self.go_on.set()
        self.thread.join(LONG)
        return self.failed


def test_after_the_end_neither_a_write_nor_a_file_step_begins(
    engine: Engine, lease: WriterLease, tmp_path: Path
) -> None:
    song, new = tmp_path / "song.mp3", tmp_path / "new.mp3"
    song.write_bytes(b"old")
    new.write_bytes(b"new")
    with ThreadPoolExecutor(1) as forgotten:
        forgotten.submit(_journal, engine).result()
        assert lease.stop()
        with pytest.raises(WriterDrainingError, match="closing"):
            forgotten.submit(_journal, engine, "late").result()
        with pytest.raises(WriterLeaseUnavailableError):
            forgotten.submit(_replace, new, song).result()
    assert (song.read_bytes(), new.read_bytes()) == (b"old", b"new")
    assert writing_has_ended(engine)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM proof_events")).scalar_one() == 1


@pytest.mark.parametrize("in_a_step", (False, True))
def test_writing_is_not_given_back_while_a_song_is_changed(
    engine: Engine, lease: WriterLease, next_program: WriterLease, in_a_step: bool
) -> None:
    job = _Job(engine, (lambda: None) if in_a_step else None)
    assert lease.changes_running() == ("_Job",)
    ended: list[bool] = []
    closing = threading.Thread(target=lambda: ended.append(lease.stop(wait_seconds=LONG)))
    closing.start()
    closing.join(0.5)
    assert not ended and not next_program.acquire()
    assert job.ends() is None  # the song it was at is finished, with its journal
    closing.join(LONG)
    assert ended == [True]
    assert next_program.acquire()


def test_a_change_that_does_not_end_in_time_keeps_the_role_and_writes_no_more(
    engine: Engine, lease: WriterLease, next_program: WriterLease
) -> None:
    job = _Job(engine)
    assert lease.stop(wait_seconds=0.1) is False
    assert not next_program.acquire()
    assert isinstance(job.ends(), WriterDrainingError)
    # Also once it has ended: the process is asked to end with the role.
    assert lease.stop() is False
    assert not next_program.acquire()


def test_a_known_running_change_keeps_the_role_at_once(
    engine: Engine, lease: WriterLease, next_program: WriterLease
) -> None:
    assert lease.stop(release=False) is False
    assert not next_program.acquire()
    with pytest.raises(WriterDrainingError):
        _journal(engine)


def test_a_hand_over_waits_for_a_change_and_this_program_writes_on_if_it_does_not_end(
    engine: Engine, lease: WriterLease, next_program: WriterLease
) -> None:
    job = _Job(engine, lambda: None)
    assert lease.release(wait_seconds=0.1) is False
    assert lease.writes_admitted() and not next_program.acquire()
    assert job.ends() is None
    _journal(engine, "two")
    assert lease.release() is True
    assert next_program.acquire()


def test_a_thread_whose_role_went_must_ask_for_it_again(engine: Engine, lease: WriterLease) -> None:
    with ThreadPoolExecutor(1) as thread:
        thread.submit(_journal, engine).result()
        assert lease.release()

        def step() -> None:
            with changing_files():
                pass

        with pytest.raises(WriterLeaseUnavailableError, match="gave writing back"):
            thread.submit(step).result()
        lease.acquire()
        thread.submit(_journal, engine).result()
        thread.submit(step).result()


def test_a_transaction_from_before_does_not_commit_once_another_program_may_write(
    engine: Engine, lease: WriterLease
) -> None:
    """Its write was admitted, then it waited for SQLite's lock while the role went."""

    with pytest.raises(WriterLeaseUnavailableError), engine.connect() as connection:
        connection.execute(text("DELETE FROM proof_events WHERE song = 'none'"))
        authority = lease._authority
        assert authority is not None
        authority.given_back = True
        connection.commit()


def test_a_job_that_gives_writing_back_itself_does_not_wait_for_itself(
    engine: Engine, lease: WriterLease
) -> None:
    def hands_over() -> bool:
        with one_job("hand-over"):
            _journal(engine)
            return lease.release(wait_seconds=0.1)

    with ThreadPoolExecutor(1) as thread:
        assert thread.submit(hands_over).result() is True


def test_the_lease_of_one_job_leaves_the_program_as_it_was(engine: Engine) -> None:
    own = WriterLease(engine, kind="playlist", heartbeat_seconds=3600)
    assert own.start()
    _journal(engine)
    assert own.stop(for_good=False)
    assert not writing_has_ended(engine)
    _journal(engine, "without a lease, as in a script")
    with changing_files():
        pass


def test_a_new_start_writes_again(engine: Engine, lease: WriterLease) -> None:
    assert lease.stop()
    again = WriterLease(engine, kind="desktop app", heartbeat_seconds=3600)
    assert again.start()
    _journal(engine)
    assert again.stop()
    with pytest.raises(WriterDrainingError):
        _journal(engine)


def test_a_step_that_has_begun_is_finished_with_its_inner_steps(
    engine: Engine, lease: WriterLease, tmp_path: Path
) -> None:
    song, new = tmp_path / "song.mp3", tmp_path / "new.mp3"
    song.write_bytes(b"old")
    new.write_bytes(b"new")
    job = _Job(engine, lambda: _replace(new, song))
    assert lease.stop(wait_seconds=0.1) is False
    assert isinstance(job.ends(), WriterDrainingError)
    assert song.read_bytes() == b"new"  # whole: the repair finds the old or the new song


def test_what_began_before_a_hand_over_stays_refused_and_a_new_job_writes_at_once(
    engine: Engine, lease: WriterLease, next_program: WriterLease, tmp_path: Path
) -> None:
    """The window took writing back. The song that a thread was at may be repaired by now."""

    song, new = tmp_path / "song.mp3", tmp_path / "new.mp3"
    song.write_bytes(b"old")
    new.write_bytes(b"new")
    with ThreadPoolExecutor(1) as before, ThreadPoolExecutor(1) as later:
        before.submit(_journal, engine).result()
        assert lease.release() and next_program.acquire()
        assert next_program.release() and lease.acquire()

        def new_job() -> None:
            with one_job("a new one"):
                _journal(engine, "two")
                _replace(song.with_name("other.mp3"), song)

        song.with_name("other.mp3").write_bytes(b"newer")
        later.submit(new_job).result()
        with pytest.raises(WriterLeaseUnavailableError, match="gave writing back"):
            before.submit(_replace, new, song).result()
    assert song.read_bytes() == b"newer" and new.exists()
