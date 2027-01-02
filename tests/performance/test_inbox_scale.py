"""Inbox permission checks and browsing a large folder."""

from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import text
from tests.unit.application.test_v0913_inbox_permission import Library
from tests.unit.application.test_v0913_inbox_permission import library as library
from tests.unit.db.test_v0913_inbox_arrivals import _song
from tests.unit.db.test_v0913_inbox_arrivals import sessions as sessions

from beatneat.application.inbox_rules import holds
from beatneat.db.engine import SessionFactory
from beatneat.db.inbox_repository import InboxRepository
from beatneat.domain.inbox import ArrivalState

pytestmark = pytest.mark.performance


def test_asking_before_every_write_costs_little(library: Library) -> None:
    grant = library.give()
    with library.sessions() as session:
        assert holds(grant, session)
        began = time.perf_counter()
        for _ in range(50):
            assert holds(grant, session)
        assert (time.perf_counter() - began) / 50 < 0.02


def test_a_hundred_thousand_songs_open_at_once(sessions: SessionFactory, tmp_path: Path) -> None:
    folder, other = tmp_path / "Inbox", tmp_path / "Second"
    states: tuple[ArrivalState, ...] = ("filed", "waits", "arriving", "undone")
    for start in range(0, 100_000, 20_000):
        with sessions.begin() as session:
            InboxRepository(session).add(
                [
                    replace(
                        _song(folder if number % 10 else other, f"{number:06}.flac"),
                        state=states[number % 4],
                    )
                    for number in range(start, start + 20_000)
                ]
            )
    with sessions() as session:
        songs = InboxRepository(session)
        songs.page(limit=1)
        for where in (
            lambda: songs.page(limit=100),
            lambda: songs.page(folder, limit=100),
            lambda: songs.page(folder, "waits", limit=100),
            lambda: songs.page(None, "waits", limit=100, offset=24_000),
            lambda: songs.today(folder),
            lambda: songs.counts(folder),
        ):
            began = time.perf_counter()
            assert where()
            assert time.perf_counter() - began < 0.25
        page, total = songs.page(folder, "waits", limit=100)
        assert (len(page), total) == (100, 25_000)
        # Counted in an index alone, so 300,000 songs take a tenth of a second and not half.
        plan = session.execute(
            text(
                "EXPLAIN QUERY PLAN SELECT step, state, count(*) FROM inbox_arrivals"
                " WHERE folder=1 GROUP BY step, state"
            )
        )
        assert any("COVERING INDEX inbox_arrivals_folder_step" in row[3] for row in plan)
