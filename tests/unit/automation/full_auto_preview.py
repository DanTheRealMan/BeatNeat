"""A fixed Full Auto confirmation for tests that replace the real file preview."""

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any


def confirmed_preview(expected: Sequence[Path]) -> Callable[..., dict[str, Any]]:
    paths = list(expected)

    def preview(selected: list[Path], *, _verify_sources: bool) -> dict[str, Any]:
        assert _verify_sources is True
        assert list(selected) == paths
        return {
            "preview_id": "confirmed",
            "confirmation_id": "confirmed",
            "preview": {"paths": [str(path) for path in paths]},
        }

    return preview
