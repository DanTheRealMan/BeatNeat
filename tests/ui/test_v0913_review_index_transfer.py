"""0.9.13: the Review list's rows travel to the worker processes and back as plain values.

The pool packs and unpacks what it sends in threads of its own, and they never wait for a busy
window. A frozen dataclass with slots is packed and unpacked by Python code, field by field. The
index of 200,172 songs arrived as as many objects: for eight seconds after the start every page
that opened took turns with that thread, and some took three times as long.
"""

from __future__ import annotations

import io
import pickle
from collections.abc import Callable, Iterator, Sequence
from dataclasses import fields, is_dataclass
from pathlib import Path
from typing import Any

import pytest
from tests.integration.test_v0836rc_queue_workers import _item

from beatneat.application.parallel_work import _work_chunk
from beatneat.config import UserSettings
from beatneat.ui import review_queue_index
from beatneat.ui.review_queue_index import build_review_queue_index


def _index(items: Sequence[Any], processes: int) -> Any:
    return build_review_queue_index(
        items, settings=UserSettings(), roots=(), processes=processes, yield_gil=lambda: None
    )


def test_the_rows_cross_to_the_workers_and_back_without_python_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    items = [_item(tmp_path / f"track-{number}.mp3", number) for number in range(200)]
    expected = _index(items, 1)
    packed_by_python: set[str] = set()

    def crossed(value: Any) -> Any:
        class Reader(pickle.Unpickler):
            def find_class(self, module: str, name: str) -> Any:
                found = super().find_class(module, name)
                if is_dataclass(found):
                    packed_by_python.add(name)
                return found

        return Reader(io.BytesIO(pickle.dumps(value, protocol=pickle.HIGHEST_PROTOCOL))).load()

    def pool(
        function: Callable[[Any], Any], rows: Sequence[Any], *, chunk_size: int, **_options: Any
    ) -> Iterator[Any]:
        for start in range(0, len(rows), chunk_size):
            chunk = crossed(rows[start : start + chunk_size])
            for worked, result in crossed(_work_chunk(function, chunk)[0]):
                assert worked, result
                yield result

    monkeypatch.setattr(review_queue_index, "ordered_map", pool)
    index = _index(items, 4)

    assert packed_by_python == set()
    for part in fields(expected):
        value = getattr(expected, part.name)
        if isinstance(value, (list, dict, tuple)):
            assert getattr(index, part.name) == value, part.name
    assert len(index.cells) == len(items)
