"""Review's warning lookup stays bounded while the large queue warms up."""

from dataclasses import replace
from time import perf_counter

import pytest
from tests.ui.test_v0833a_responsive_review import _item

from beatneat.config import UserSettings
from beatneat.ui.review_queue_index import build_review_queue_index

pytestmark = pytest.mark.performance


def test_painting_the_library_never_indexes_the_queue(tmp_path):
    first, last = _item(tmp_path, 0), _item(tmp_path, 299_999)
    sample = build_review_queue_index([first, last], settings=UserSettings(), roots=(tmp_path,))
    # Only the new lookup reads items. Share the other rows so the test fits on the laptop.
    index = replace(sample, items=[first] * 299_999 + [last], _position_by_record=None)
    start = perf_counter()
    assert index.loaded_record(last.inventory_record_id) is None
    assert index._position_by_record is None
    assert perf_counter() - start < 0.25

    index.position_by_record()
    start = perf_counter()
    for _ in range(100):
        assert index.loaded_record(last.inventory_record_id) is last
    assert perf_counter() - start < 0.25
