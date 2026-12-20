"""CSV is a local presentation of all matching results, with no overwrite."""

import csv
from io import StringIO

import pytest


def _row(number):
    return {
        "path": f"  =SUM(2,3),é {number}.mp3",
        "result": "Changed by itself",
        "source": "This page",
        "checked_at": "2026-01-01T00:00:00Z",
        "recorded_at": "2025-12-01T00:00:00Z",
        "comparison": "Whole file",
        "accept": "internal",
    }


def test_all_pages_formula_escaping_and_no_private_tokens(tmp_path):
    from beatneat.application.comparison_export import save_list

    target = tmp_path / "files.csv"
    calls = []

    def page(after):
        calls.append(after)
        first = 0 if after is None else 500
        return {
            "items": [_row(i) for i in range(first, first + (500 if not first else 27))],
            "next": None if first else "different-500",
        }

    assert save_list(target, page) == 527
    assert calls == [None, "different-500"]
    text = target.read_text(encoding="utf-8-sig")
    rows = list(csv.DictReader(StringIO(text)))
    assert len(rows) == 527 and "internal" not in text
    assert rows[0]["path"] == "'  =SUM(2,3),é 0.mp3"
    assert rows[-1]["path"].endswith("526.mp3")
    assert rows[0]["result"] == "Changed by itself"


def test_failure_or_late_destination_cannot_replace_a_file(tmp_path):
    from beatneat.application.comparison_export import save_list

    target = tmp_path / "files.csv"
    unrelated = tmp_path / "files.csv.partial"
    unrelated.write_bytes(b"other")
    with pytest.raises(ValueError):
        save_list(tmp_path / "music.mp3", lambda _: {})
    with pytest.raises(ValueError):
        save_list(tmp_path / "music.mp3:side.csv", lambda _: {})

    def interrupted(after):
        if after:
            raise RuntimeError("lost connection")
        return {"items": [_row(0)], "next": "different-1"}

    with pytest.raises(RuntimeError):
        save_list(target, interrupted)
    assert list(tmp_path.iterdir()) == [unrelated]

    def late_arrival(_after):
        target.write_bytes(b"mine")
        return {"items": [_row(1)], "next": None}

    with pytest.raises(FileExistsError):
        save_list(target, late_arrival)
    with pytest.raises(FileExistsError):
        save_list(target, lambda _: {"items": [], "next": None})
    assert set(tmp_path.iterdir()) == {unrelated, target}
    assert target.read_bytes() == b"mine"
    assert unrelated.read_bytes() == b"other"
