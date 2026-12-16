"""0.7.87: an artwork pin whose image_id is null is the reviewed image by its URL.

Example: three pins
``{"provider_key": "coverartarchive", "image_id": null, "image_url": ..., "sha256": ...,
"perceptual_hash": ...}`` were refused ("An artwork choice is {provider_key, image_id} ...") and
had to be pinned again by URL. A null optional field now counts as absent, in Full Auto's
``artwork_choices``, a tranche's cover and ``artwork.cover_only``; a pin left without any image
is refused naming the null.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from beatneat.automation.service import (
    _cover_only_choice,
    _normalized_full_auto_artwork_choices,
)

URL = (
    "https://coverartarchive.org/release/396310d8-2e20-4517-adca-c130e32f2bcc/28290823873-1200.jpg"
)
SHA256 = "96d58adcf3299d7407494b9a5403a5f202fe990ffa52b846b0f1aa60b6a7415f"
PIN: dict[str, Any] = {
    "provider_key": "coverartarchive",
    "image_id": None,
    "image_url": URL,
    "sha256": SHA256,
    "perceptual_hash": "39f0e4cc8ca98fc6",
}


def test_the_production_pin_is_a_url_pin(tmp_path: Path) -> None:
    path = tmp_path / "Pavement - Greenlander.mp3"

    (choice,) = _normalized_full_auto_artwork_choices({str(path): PIN}, allowed_paths=[path])

    assert choice == {
        "path": str(path),
        "image_url": URL,
        "provider_key": "coverartarchive",
        "sha256": SHA256,
        "perceptual_hash": "39f0e4cc8ca98fc6",
    }
    # The same pin with its representative kind and the small-cover acceptance keeps both.
    (marked,) = _normalized_full_auto_artwork_choices(
        {str(path): {**PIN, "representative_kind": "artist_album", "allow_small": True}},
        allowed_paths=[path],
    )
    assert marked["representative_kind"] == "artist_album" and marked["allow_small"] is True
    assert marked["image_url"] == URL and "image_id" not in marked


def test_other_null_optional_fields_count_as_absent(tmp_path: Path) -> None:
    path = tmp_path / "a.mp3"
    (choice,) = _normalized_full_auto_artwork_choices(
        {
            str(path): {
                "provider_key": "deezer",
                "image_id": 259213,
                "image_url": None,
                "sha256": None,
                "perceptual_hash": None,
            }
        },
        allowed_paths=[path],
    )
    assert choice == {"path": str(path), "provider_key": "deezer", "image_id": 259213}


@pytest.mark.parametrize(
    ("pin", "words"),
    [
        ({"provider_key": "coverartarchive", "image_id": None}, "image_id is null"),
        (
            {"provider_key": "coverartarchive", "image_id": None, "sha256": SHA256},
            "image_id is null",
        ),
        ({"provider_key": "deezer", "image_id": "259213"}, "image_id is str '259213'"),
        ({"provider_key": "deezer"}, "image_id is missing"),
        ({"provider_key": "deezer", "image_id": 1, "why": "x"}, "unknown field(s) why"),
    ],
)
def test_a_pin_without_an_image_is_refused_naming_the_problem(
    tmp_path: Path, pin: dict[str, Any], words: str
) -> None:
    path = tmp_path / "a.mp3"
    with pytest.raises(ValueError) as raised:
        _normalized_full_auto_artwork_choices({str(path): pin}, allowed_paths=[path])
    assert words in str(raised.value)


def test_cover_only_takes_the_same_pin_by_its_url() -> None:
    choice = _cover_only_choice(**PIN)
    assert choice == {
        "image_url": URL,
        "provider_key": "coverartarchive",
        "sha256": SHA256,
        "perceptual_hash": "39f0e4cc8ca98fc6",
    }


def test_a_tranche_accepts_the_pin_as_an_items_cover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.automation.test_v0782_tranche_jobs import Library

    library = Library(tmp_path, monkeypatch, "null-image-id")
    try:
        items = library.items()
        items[2] = {**items[2], "decision": "keep", "cover": dict(PIN)}
        preview = library.service.preview_tranche(items, name="null image_id")
        assert preview["problems"] == [], preview["problems"]
    finally:
        library.close()
