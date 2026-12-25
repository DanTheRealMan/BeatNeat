"""0.9.9: a run whose program ended is interrupted, also when another program has its number now.

A computer gives the number of a process that ended to a new one. The owner of a run went by the
number alone, so such a run was "running" for ever: nothing worked on it, and nothing offered
Continue.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from beatneat import process_alive
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation import run_owners
from beatneat.automation.service import AutomationService
from beatneat.db.operation_run_repository import OperationRunRepository
from beatneat.process_alive import process_started_at, program_still_runs


@pytest.fixture
def other() -> Iterator[int]:
    """Another program that runs during the test."""

    child = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    yield child.pid
    child.communicate(b"\n", timeout=60)


def _owner(pid: int, born: int | None) -> str:
    birth = "" if born is None else f".p{born}"
    return f"{socket.gethostname()}:{pid}:0123abcd{birth}"


def test_a_new_owner_says_when_its_program_started() -> None:
    first, second = run_owners.new_owner(), run_owners.new_owner()
    assert first != second
    host, pid, token = first.split(":")
    assert (host, int(pid)) == (socket.gethostname(), os.getpid())
    assert token.endswith(f".p{process_started_at(os.getpid())}")
    # The column of the table holds 128 letters.
    assert len(f"{'h' * 64}:{first.removeprefix(host + ':')}") <= 128


def test_a_program_with_another_start_only_has_the_number(
    other: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    born = process_started_at(other)
    assert born is not None
    assert program_still_runs(_owner(other, born), other)
    assert not program_still_runs(_owner(other, born - 1), other)
    # What an older version wrote says no start, and neither does a token that only looks like one.
    assert program_still_runs(_owner(other, None), other)
    assert program_still_runs(f"host:{other}:0123.pabc", other)
    # A start that can't be read is no evidence of an end.
    monkeypatch.setattr(process_alive, "process_started_at", lambda _pid: None)
    assert program_still_runs(_owner(other, born - 1), other)
    assert not program_still_runs(_owner(other, born), other, lambda _pid: False)


@pytest.mark.parametrize(
    ("start", "status"),
    [
        (lambda born: born, "running"),
        (lambda _born: None, "running"),
        (lambda born: born - 1, "interrupted"),
    ],
    ids=["the same program", "an older version's run", "another program has its number"],
)
def test_a_run_and_home_say_whether_its_program_still_runs(
    tmp_path: Path, other: int, start: Callable[[int], int | None], status: str
) -> None:
    born = process_started_at(other)
    assert born is not None
    owner = _owner(other, start(born))
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-owners")
    run_id = uuid4().hex
    with closing(AutomationService.open(seeded.app_paths)) as service:
        with service.session_factory.begin() as session:
            OperationRunRepository(session.connection()).insert(
                run_id=run_id,
                operation="library.convert_formats.execute",
                lane=None,
                status="running",
                transport="http",
                arguments={"confirmation_id": "a" * 64},
                items=(),
                owner=owner,
                owner_process_id=other,
                progress={},
            )
        assert service.get_operation_run(run_id)["status"] == status
        with service.session_factory() as session:
            (card,) = OperationRunRepository(session.connection()).home_run_cards(
                interrupted_since=(datetime.now(UTC) - timedelta(days=1)).isoformat(),
                process_exists=process_alive.process_is_running,
                host=socket.gethostname(),
            )
        assert card.status == status
    # The writer goes on: the run's lease is the current one, but not its program's any more.
    now = datetime.now(UTC)
    lease = ("holder", now.isoformat(), now.isoformat())
    ended = status == "interrupted"
    seen = {"lease": lease, "process_exists": process_alive.process_is_running, "now": now}
    assert run_owners.owns(owner, other, "holder", **seen) is not ended
    updated = now.isoformat()
    assert run_owners.recoverable(owner, other, updated, writer="holder", **seen) is ended
