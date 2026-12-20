"""Show the same album picture Undo preview as Activity, using fictional receipts."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

if TYPE_CHECKING:
    from PySide6.QtWidgets import QWidget


def capture(root: Path, save: Callable[[QWidget, str], None]) -> None:
    from PySide6.QtCore import QRect
    from scripts.guide_pictures import caption
    from scripts.guide_widgets import _close, _show

    from beatneat.ui import write_confirmation
    from beatneat.ui.album_picture_undo import picture_review

    def picture(key: str, album: str) -> dict[str, str]:
        target = caption(str(root / "library" / album / "folder.jpg"), root)
        return {"operation_id": key, "album": album, "target": target}

    first = picture("first", "Low Tide")
    changed = picture("changed", "Autumn Lights")
    last = picture("last", "Harbor Lines")
    # Activity remembers the save order. The preview lists matching files newest first.
    review = picture_review(
        "guide",
        {item["operation_id"]: item["target"] for item in (first, changed, last)},
        {
            "group_id": "guide",
            "confirmation_id": "guide-only",
            "status": "ready",
            "total": 3,
            "count": 2,
            "items": [last, first],
            "skipped": [
                {
                    **changed,
                    "state": "changed",
                    "reason": "The published album cover changed after the write.",
                }
            ],
        },
    )
    with patch.object(write_confirmation, "screen_geometry", return_value=QRect(0, 0, 1920, 1200)):
        dialog = write_confirmation.StructuredWriteDialog(review.spec)
        try:
            _show(dialog, dialog.width(), dialog.height())
            save(dialog, "album-picture-undo")
        finally:
            _close(dialog)
