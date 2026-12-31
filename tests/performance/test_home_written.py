"""Home reads the evidence for a batch of leveled songs together."""

from time import perf_counter

import pytest
from sqlalchemy import event
from tests.integration.test_rv5_verify_single_row_cost import _library
from tests.unit.db.test_media_server_receipts import _conversion

from beatneat.application.home_files import written_songs
from beatneat.db.engine import create_session_factory

pytestmark = pytest.mark.performance


def test_written_with_two_hundred_levelings(tmp_path):
    engine, _ = _library(tmp_path, 299_999)
    try:
        factory = create_session_factory(engine)
        for number in range(2, 202):
            song = tmp_path / f"song-{number}.mp3"
            _conversion(
                factory,
                song,
                song,
                tmp_path / "Recovery",
                operation_id=f"{number:032x}",
                retire_source=True,
                write_kind="audio_leveling",
            )
        reads = 0

        @event.listens_for(engine, "before_cursor_execute")
        def count_reads(*_args):
            nonlocal reads
            reads += 1

        timings = []
        for _ in range(3):
            reads = 0
            start = perf_counter()
            assert written_songs(factory, 7) == 200
            timings.append(round(perf_counter() - start, 4))
        print(f"Written with 300,000 songs and 200 levelings: {timings} s, {reads} statements")
        assert reads < 40
        assert max(timings) < 0.25
    finally:
        engine.dispose()
