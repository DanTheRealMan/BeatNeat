"""What the browser says about damaged files that Apply repairs before it writes their tags."""

from pathlib import Path
from typing import Any

import pytest

from beatneat.automation.browser_review.app import _apply_job_summary
from beatneat.automation.browser_review.apply_authority import ApplyRefused
from beatneat.automation.browser_review.apply_preview import _repair_lines
from beatneat.db.inventory_scope import normalize_path

_TRIM = "Repair: trim 1 truncated final frame (150 bytes)"


def _document(name: str, *texts: str) -> dict[str, Any]:
    return {
        "path": str(Path("C:/Music") / name),
        "steps": [{"kind": "final_frames", "text": text} for text in texts],
    }


def test_each_repair_is_named_on_its_own_track() -> None:
    one, two = _document("One.mp3", _TRIM), _document("Two.mp3", _TRIM, "Repair: rewrite")
    untouched = _document("Three.mp3")
    lines = _repair_lines([one, untouched, two])
    assert list(lines) == [normalize_path(one["path"]), normalize_path(two["path"])]
    (line,) = lines[normalize_path(one["path"])]
    assert line.startswith(_TRIM) and "before the tags" in line and "its own Undo" in line
    assert "C:" not in line and "One.mp3" not in line
    assert len(lines[normalize_path(two["path"])]) == 2
    assert _repair_lines(one).keys() == {normalize_path(one["path"])}
    assert _repair_lines(None) == {} and _repair_lines([]) == {}


@pytest.mark.parametrize(
    "repairs",
    [
        "text",
        [{"steps": [{"text": _TRIM}]}],
        [_document("One.mp3", "")],
        {"path": "x", "steps": [1]},
    ],
)
def test_a_repair_without_words_or_place_goes_to_the_desktop(repairs: object) -> None:
    with pytest.raises(ApplyRefused, match="repair cannot be shown"):
        _repair_lines(repairs)


def _message(status: str, **result: Any) -> str:
    document = {"result": {"cancelled": True, **result}, "item_count": 3}
    return str(_apply_job_summary(document, status)["apply_message"])


@pytest.mark.parametrize("status", ["cancelled", "paused"])
def test_a_stop_before_the_tags_counts_the_files_it_changed(status: str) -> None:
    one = {"path": "C:/Music/One.mp3"}
    two = {"path": "C:/Music/Two.mp3"}
    assert "repaired" not in _message(status)
    assert " 1 damaged file was repaired first and stays repaired" in _message(
        status, repairs_kept=[one, one]
    )
    both = _message(status, repairs_kept=[one, two], not_put_back=[two])
    assert "2 damaged files were repaired first" in both and "1 file isn't back" in both
    assert "C:/" not in both


def test_a_batch_that_was_put_back_mentions_no_repair() -> None:
    assert "repaired" not in _message("cancelled", stopped=None, repairs_kept=[{"path": "x"}])
