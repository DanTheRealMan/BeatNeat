"""Reviewed artwork choices bound into a Full Auto preview (v0.7.2)."""

from pathlib import Path

import pytest

from beatneat.automation.service import (
    _artwork_choices_argument,
    _normalized_full_auto_artwork_choices,
)


def test_choices_are_validated_sorted_and_scoped_to_the_batch(tmp_path: Path) -> None:
    first, second = tmp_path / "b.mp3", tmp_path / "a.mp3"
    choices = _normalized_full_auto_artwork_choices(
        {
            str(first): {"provider_key": "deezer", "image_id": 259213},
            str(second): {"keep_current": True},
        },
        allowed_paths=[first, second],
    )
    assert choices == [
        {"path": str(second), "keep_current": True},
        {"path": str(first), "provider_key": "deezer", "image_id": 259213},
    ]
    assert _normalized_full_auto_artwork_choices(None, allowed_paths=[first]) == []


@pytest.mark.parametrize(
    "choice",
    [
        {"provider_key": "deezer"},
        {"provider_key": "deezer", "image_id": "259213"},
        {"provider_key": "deezer", "image_id": True},
        {"keep_current": True, "provider_key": "deezer"},
        {"keep_current": False},
        {"provider_key": "", "image_id": 1},
    ],
)
def test_malformed_choices_are_rejected(tmp_path: Path, choice: dict[str, object]) -> None:
    path = tmp_path / "a.mp3"
    with pytest.raises(ValueError):
        _normalized_full_auto_artwork_choices({str(path): choice}, allowed_paths=[path])


def test_a_choice_outside_the_batch_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="outside the batch"):
        _normalized_full_auto_artwork_choices(
            {str(tmp_path / "other.mp3"): {"keep_current": True}},
            allowed_paths=[tmp_path / "a.mp3"],
        )


def test_operation_argument_is_optional() -> None:
    assert _artwork_choices_argument(None) == {}
    assert _artwork_choices_argument({"x": {"keep_current": True}}) == {
        "artwork_choices": {"x": {"keep_current": True}}
    }
    with pytest.raises(ValueError):
        _artwork_choices_argument(["x"])
