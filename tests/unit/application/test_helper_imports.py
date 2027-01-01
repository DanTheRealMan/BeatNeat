"""Exercise the same pickle boundary as a first job in a clean spawned interpreter."""

import sys

import pytest

from beatneat.application.parallel_work import WorkerPool


def _loaded(*work):
    return set(sys.modules).intersection(
        {"PySide6", "numpy", "onnxruntime", "beatneat.db.models", "sqlalchemy"}
    )


@pytest.mark.parametrize("job", ["review", "cover", "scan"])
def test_helpers_load_only_their_own_dependencies(job):
    if job == "review":
        from beatneat.ui.review_queue_index import _row_values

        work = (_row_values,)
    elif job == "cover":
        from beatneat.automation.cover_facts_runs import ReadTarget, _read_in_worker

        work = (_read_in_worker, ReadTarget(1, "sample.mp3", 1, 1))
    else:
        from beatneat.application.scan_service import (
            _inspection_outcome,
            inspect_with_playlist_tags,
        )

        work = (_inspection_outcome, inspect_with_playlist_tags)

    pool = WorkerPool()
    executor = pool.acquire(1)
    try:
        loaded = executor.submit(_loaded, *work).result(timeout=30)
        if job == "review":
            loaded -= {"beatneat.db.models", "sqlalchemy"}
        assert not loaded
    finally:
        pool.release(executor)
        pool.close()
