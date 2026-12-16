"""0.8.65 verification (bus 0166, lows): the reviewed-cover store's index has one writer at a time
across processes.

The desktop and the automation server keep pictures in the same store beside the database.
Before, each held only its own thread lock: both could read the index, add their own picture and
save, and the second save dropped the first one's entry. Two stores on one folder stand for the
two processes here (the lock is the operating system's, on its own file handle).
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0796c_cover_store_index import _jpeg, _put

import beatneat.application.reviewed_cover_store as store_module
from beatneat.application.reviewed_cover_store import ReviewedCoverStore


@pytest.fixture(autouse=True)
def _fresh_index_cache() -> Iterator[None]:
    store_module._INDEX_CACHE.clear()
    yield
    store_module._INDEX_CACHE.clear()


def test_a_second_process_waits_for_the_first_ones_save_and_keeps_both_pictures(
    tmp_path: Path,
) -> None:
    root = tmp_path / "reviewed-covers"
    first, second = ReviewedCoverStore(root), ReviewedCoverStore(root)
    inside, go = threading.Event(), threading.Event()
    save = first._save_index

    def held_save(index: dict[str, Any]) -> None:
        inside.set()  # the first process read the index and is about to save it
        assert go.wait(20)
        save(index)

    first._save_index = held_save  # type: ignore[method-assign]
    red, blue = _jpeg(64, (200, 40, 40)), _jpeg(64, (40, 40, 200))
    writer = threading.Thread(target=_put, args=(first, red))
    writer.start()
    assert inside.wait(20)
    other = threading.Thread(target=_put, args=(second, blue))
    other.start()

    other.join(0.5)
    blocked = other.is_alive()  # before, it saved at once, and its entry was then lost
    go.set()
    writer.join(20)
    other.join(20)

    assert blocked
    reader = ReviewedCoverStore(root)
    for data in (red, blue):
        assert reader.for_pin(hashlib.sha256(data).hexdigest()) is not None
    assert reader.summary()["object_count"] == 2
