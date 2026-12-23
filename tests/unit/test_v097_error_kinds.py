"""Refusals are recognized by their kind, never by their wording (0.9.7)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from concurrent.futures import Future
from pathlib import Path
from typing import Any, ClassVar

import pytest
from sqlalchemy.exc import OperationalError

from beatneat.application import parallel_work
from beatneat.application.cover_fact_reader import read_cover_facts
from beatneat.application.genre_history import reads
from beatneat.audio.id3_reader import EmbeddedPictureRefused
from beatneat.audio.matroska_media import read_matroska_front_cover
from beatneat.audio.synthetic_media import write_matroska
from beatneat.db.sqlite_library import sqlite_error_is


def _sqlite_error(text: str, code: int | None) -> sqlite3.OperationalError:
    error = sqlite3.OperationalError(text)
    if code is not None:
        error.sqlite_errorcode = code  # type: ignore[attr-defined]
    return error


def _wrapped(text: str, code: int | None) -> OperationalError:
    return OperationalError("SELECT 1", {}, _sqlite_error(text, code))


# Cover facts -------------------------------------------------------------------------------------


def test_a_refused_picture_is_unreadable_whatever_its_wording(tmp_path: Path) -> None:
    path = tmp_path / "a.mp3"
    path.write_bytes(b"\xff\xfb\x90\x64" + b"\x00" * 64)

    def refused(_path: Any) -> Any:
        raise EmbeddedPictureRefused("Too big to show.")

    def other(_path: Any) -> Any:
        raise ValueError("The artwork frame of this tag does not parse.")

    assert read_cover_facts(path, reader=refused).status == "picture_unreadable"
    assert read_cover_facts(path, reader=other).status == "tag_unreadable"


def test_an_oversized_matroska_cover_is_a_refused_picture(tmp_path: Path) -> None:
    from io import BytesIO

    from PIL import Image

    data = BytesIO()
    Image.new("RGB", (8, 8), (10, 20, 30)).save(data, format="PNG")
    path = write_matroska(
        tmp_path / "song.mka", attachments=[("cover.png", "image/png", data.getvalue())]
    )

    def small(item: Any) -> Any:
        return read_matroska_front_cover(item, maximum_bytes=16)

    with pytest.raises(EmbeddedPictureRefused):
        small(path)
    assert read_cover_facts(path, reader=small).status == "picture_unreadable"


# SQLite result codes -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "codes", "expected"),
    [
        (_sqlite_error("anything at all", sqlite3.SQLITE_BUSY), (sqlite3.SQLITE_BUSY,), True),
        # An extended code counts as its primary code (SQLITE_BUSY_SNAPSHOT).
        (_sqlite_error("x", sqlite3.SQLITE_BUSY | (2 << 8)), (sqlite3.SQLITE_BUSY,), True),
        (_wrapped("database is locked", sqlite3.SQLITE_ERROR), (sqlite3.SQLITE_BUSY,), False),
        (_wrapped("odd text", sqlite3.SQLITE_LOCKED), (5, sqlite3.SQLITE_LOCKED), True),
        # Without a code only SQLite's whole sentence counts.
        (_wrapped("database is locked", None), (sqlite3.SQLITE_BUSY,), True),
        (_wrapped("Database Is Locked ", None), (sqlite3.SQLITE_BUSY,), True),
        (_wrapped("the database is locked by a busy reader", None), (5, 6), False),
        (RuntimeError("unable to open database file"), (sqlite3.SQLITE_CANTOPEN,), True),
        (RuntimeError("unable to open database file"), (sqlite3.SQLITE_BUSY,), False),
    ],
)
def test_sqlite_errors_are_recognized_by_their_result_code(
    error: BaseException, codes: tuple[int, ...], expected: bool
) -> None:
    assert sqlite_error_is(error, *codes) is expected


# The genre worker --------------------------------------------------------------------------------


class _FailingExecutor:
    """A process pool whose read fails with the next error."""

    error: ClassVar[BaseException | None] = None

    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        pass

    def submit(self, *_args: Any, **_kwargs: Any) -> Future[Any]:
        future: Future[Any] = Future()
        assert _FailingExecutor.error is not None
        future.set_exception(_FailingExecutor.error)
        return future

    def shutdown(self, wait: bool = True, cancel_futures: bool = False) -> None:
        pass


@pytest.fixture
def failing_pool(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(parallel_work, "ProcessPoolExecutor", _FailingExecutor)
    monkeypatch.setattr(reads, "_database_for_worker", lambda _factory: "library.sqlite3")
    monkeypatch.setattr(reads, "_worker_read", lambda *_args: "read here")
    reads.shutdown_worker(wait_seconds=0.1)
    reads.reopen_worker()
    try:
        yield
    finally:
        reads.shutdown_worker(wait_seconds=0.1)
        reads.reopen_worker()


def test_a_worker_that_cannot_open_the_database_reads_here(failing_pool: None) -> None:
    _FailingExecutor.error = _wrapped("cannot open the shared library file", 14 | (1 << 8))
    assert reads.in_worker("read_taxonomy", object()) == "read here"


def test_another_worker_error_naming_the_sentence_is_raised(failing_pool: None) -> None:
    error = _wrapped("no such table: unable to open database file", sqlite3.SQLITE_ERROR)
    _FailingExecutor.error = error
    with pytest.raises(OperationalError) as raised:
        reads.in_worker("read_taxonomy", object())
    assert raised.value is error
