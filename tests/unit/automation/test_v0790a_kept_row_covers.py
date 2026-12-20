"""0.7.90 (part A): rule (as), ``reviewed_cover_replace_on``.

"On keep rows, replace a reviewed or embedded cover ONLY when it is wrong or missing, not merely
small or from a foreign edition." Under ``wrong_or_missing`` (default) a kept row's current cover
stays when the reviewed cover is the same picture (a larger rendition) or the pin says it replaces
a small or another edition's cover; a missing cover, a pin that says the current one is wrong, or
another picture is written. ``also_small_or_foreign`` writes it in every case (before 0.7.90).
Images are made in memory; no file is written.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image, ImageDraw

import beatneat.automation.service as service_module
from beatneat.automation.service import (
    _FULL_AUTO_COVER_RULE_DEFAULTS,
    COVER_REPLACE_REASONS,
    _normalized_full_auto_artwork_choices,
    _reviewed_cover_keeps_current,
)
from beatneat.config import UserSettings

_SOURCE = Path("M:/Music/Kept/01 Song.mp3")


def _picture(size: int, *, variant: int = 0) -> bytes:
    image = Image.new("RGB", (size, size), (240, 240, 240))
    draw = ImageDraw.Draw(image)
    if variant == 0:
        draw.rectangle((0, 0, size // 2, size), fill=(20, 40, 160))
        draw.ellipse((size // 4, size // 4, size * 3 // 4, size * 3 // 4), fill=(200, 30, 30))
    else:
        draw.rectangle((0, size // 2, size, size), fill=(10, 120, 30))
        draw.polygon(((0, 0), (size, 0), (size // 2, size // 2)), fill=(250, 200, 0))
    out = BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


@pytest.fixture
def current_cover(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {"data": _picture(300)}
    monkeypatch.setattr(
        service_module,
        "read_media_embedded_front_cover",
        lambda _path: None if state["data"] is None else SimpleNamespace(data=state["data"]),
    )
    return state


def test_the_default_keeps_a_kept_rows_cover_unless_wrong_or_missing(
    current_cover: dict[str, Any],
) -> None:
    assert UserSettings().reviewed_cover_replace_on == "wrong_or_missing"
    larger_same = _picture(1200)
    another = _picture(1200, variant=1)
    # A larger rendition of the same picture: merely small, kept.
    assert _reviewed_cover_keeps_current(_SOURCE, {}, larger_same, "wrong_or_missing") == (
        "same_picture"
    )
    # Another picture: the reviewer judged the current cover wrong.
    assert _reviewed_cover_keeps_current(_SOURCE, {}, another, "wrong_or_missing") is None
    # The pin says why.
    for reason in ("small", "foreign_edition"):
        assert (
            _reviewed_cover_keeps_current(
                _SOURCE, {"replace_reason": reason}, another, "wrong_or_missing"
            )
            == reason
        )
    for reason in ("wrong", "missing"):
        assert (
            _reviewed_cover_keeps_current(
                _SOURCE, {"replace_reason": reason}, larger_same, "wrong_or_missing"
            )
            is None
        )
    # A file without a cover always gets the reviewed one.
    current_cover["data"] = None
    assert _reviewed_cover_keeps_current(_SOURCE, {}, larger_same, "wrong_or_missing") is None


def test_also_small_or_foreign_writes_it_in_every_case(current_cover: dict[str, Any]) -> None:
    for choice in ({}, {"replace_reason": "small"}, {"replace_reason": "foreign_edition"}):
        assert (
            _reviewed_cover_keeps_current(_SOURCE, choice, _picture(1200), "also_small_or_foreign")
            is None
        )


def test_the_pin_takes_a_replace_reason(tmp_path: Path) -> None:
    assert COVER_REPLACE_REASONS == ("wrong", "missing", "small", "foreign_edition")
    path = tmp_path / "a.mp3"
    choices = _normalized_full_auto_artwork_choices(
        {str(path): {"provider_key": "coverartarchive", "image_id": 1, "replace_reason": "small"}},
        allowed_paths=[path],
    )
    assert choices[0]["replace_reason"] == "small"
    with pytest.raises(ValueError, match="replace_reason"):
        _normalized_full_auto_artwork_choices(
            {str(path): {"provider_key": "coverartarchive", "image_id": 1, "replace_reason": "x"}},
            allowed_paths=[path],
        )


def test_the_setting_is_bound_into_full_auto_only_when_changed() -> None:
    assert _FULL_AUTO_COVER_RULE_DEFAULTS["reviewed_cover_replace_on"] == "wrong_or_missing"
    assert UserSettings(
        reviewed_cover_replace_on="also_small_or_foreign"
    ).reviewed_cover_replace_on == ("also_small_or_foreign")
    with pytest.raises(ValueError):
        UserSettings(reviewed_cover_replace_on="always")  # type: ignore[arg-type]
