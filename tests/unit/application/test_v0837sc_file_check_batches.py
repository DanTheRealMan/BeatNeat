"""0.8.37 (part SC): the Duplicates comparison stores the checks it measured together.

Each stored check (``file_checks.FileCheckMemory.remember``) was its own transaction; its commit
(about 16 ms, the write-ahead log flushed) was most of a look-alike group's comparison time. The
checks are now kept and stored ``STORE_BATCH`` at a time, the rest by ``flush`` (the comparison
calls it when it ends); a check kept and not yet stored is recalled exactly as its stored row
would be, and the same rows end in ``file_check_memory``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import event, text

from beatneat.application import file_checks
from beatneat.application.file_checks import FileCheckMemory, identity_of
from beatneat.db.engine import create_database, create_session_factory


def _files(root: Path, count: int) -> list[str]:
    root.mkdir(parents=True, exist_ok=True)
    paths = []
    for index in range(count):
        path = root / f"{index:03d} Title.mp3"
        path.write_bytes(b"ID3" + bytes([index % 256]) * (100 + index))
        paths.append(str(path))
    return paths


def _rows(factory: Any) -> list[tuple[Any, ...]]:
    with factory() as session:
        return [
            tuple(row)
            for row in session.execute(
                text(
                    "SELECT normalized_path, check_kind, size_bytes, modified_time_ns, "
                    "check_version, result FROM file_check_memory ORDER BY 1, 2"
                )
            )
        ]


def test_checks_are_stored_together_and_recalled_before_they_are(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    commits: list[int] = []
    event.listen(engine, "commit", lambda _connection: commits.append(1))
    factory = create_session_factory(engine)
    paths = _files(tmp_path / "Music", 150)
    memory = FileCheckMemory(factory, may_store=True)
    for index, path in enumerate(paths):
        _found, before = memory.recall(path, "file_sha256")
        assert before == identity_of(path)
        memory.remember(path, "file_sha256", {"digest": f"{index:064x}"}, before)
    # 150 checks: two full batches stored (one commit each), 22 kept; before 0.8.37 150 commits.
    assert len(commits) == 2
    assert memory.stored == 2 * file_checks.STORE_BATCH
    # A kept check is recalled from what was kept, as from its row once stored.
    kept, identity = memory.recall(paths[-1], "file_sha256")
    assert kept == {"digest": f"{149:064x}"} and identity == identity_of(paths[-1])
    assert memory.recalled == 1
    # A later check of the same file and kind replaces the kept one.
    memory.remember(paths[-1], "file_sha256", {"digest": "f" * 64}, identity)
    assert memory.flush() == 150 - 2 * file_checks.STORE_BATCH
    assert memory.flush() == 0
    assert memory.stored == 150 and len(commits) == 3
    stored = _rows(factory)
    assert len(stored) == 150
    assert stored[-1][-1] == '{"digest":"' + "f" * 64 + '"}'

    # The same rows as one transaction per check gave (0.8.36).
    other = create_session_factory(create_database(tmp_path / "other.sqlite3"))
    single = FileCheckMemory(other, may_store=True)
    for index, path in enumerate(paths):
        single.remember(path, "file_sha256", {"digest": f"{index:064x}"}, identity_of(path))
        single.flush()
    single.remember(paths[-1], "file_sha256", {"digest": "f" * 64}, identity_of(paths[-1]))
    single.flush()
    assert _rows(other) == stored


def test_a_comparison_that_may_not_store_keeps_nothing(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = _files(tmp_path / "Music", 1)[0]
    memory = FileCheckMemory(factory, may_store=False)
    assert memory.remember(path, "integrity", {"verdict": "ok"}, identity_of(path)) is False
    assert memory.flush() == 0 and memory.stored == 0 and _rows(factory) == []
    # A changed file is not kept either.
    stored = FileCheckMemory(factory, may_store=True)
    before = identity_of(path)
    Path(path).write_bytes(b"changed since")
    assert stored.remember(path, "integrity", {"verdict": "ok"}, before) is False
    assert stored.flush() == 0
