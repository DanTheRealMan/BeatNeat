"""0.7.96 part B: ``artwork.discover_representative`` takes ``keywords`` and
``content_class``; with a path and no class the file's class by its names is used. Synthetic
sandbox (UAT seed), fake sources; no network."""

from __future__ import annotations

from typing import Any

import pytest
from tests.unit.automation.test_v0786_representative_covers import _open, seeded

__all__ = ["seeded"]


def test_discovery_takes_keywords_and_a_content_class(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    track = seeded.values_track
    service, _images = _open(seeded, monkeypatch)
    try:
        asked = service.invoke(
            "artwork.discover_representative",
            {"path": str(track), "keywords": ["  frogs  on a log "], "content_class": "commercial"},
        )
        named = service.invoke("artwork.discover_representative", {"path": str(track)})
        with pytest.raises(ValueError, match="content_class"):
            service.discover_representative_artwork(track, content_class="poster")
        with pytest.raises(ValueError, match="keywords"):
            service.discover_representative_artwork(track, keywords="frogs")  # type: ignore[arg-type]
    finally:
        service.close()

    assert asked["content_class"] == "commercial"
    assert asked["keywords_searched"] == ["frogs on a log"]
    assert asked["keywords"]["queries"] == ["frogs on a log"]
    assert asked["context_id"] != named["context_id"]
    assert named["content_class"] == "music"
    assert named["keywords_searched"] is None
