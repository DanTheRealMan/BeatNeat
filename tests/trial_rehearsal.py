"""The trial's window without a screen: started by ``tests/integration/test_trial_copy.py`` behind
the trial's walls, never by hand. It opens BeatNeat's window over a throwaway demo library, looks
at it, runs one check, and closes it."""

from __future__ import annotations

import contextlib
import json
import sys
import traceback
from pathlib import Path
from typing import Any

from scripts.trial import isolation, window


def first_look(shown: Any) -> dict[str, Any]:
    """What a person sees first: the window, its page, and all that stands over them."""

    from PySide6.QtWidgets import QApplication, QWidget

    over = [w for w in QApplication.topLevelWidgets() if w.isVisible() and w is not shown]
    tour = [w for w in shown.findChildren(QWidget) if w.objectName().startswith("tour")]
    return {
        "title": shown.windowTitle(),
        "visible": shown.isVisible(),
        "page": shown.navigation.currentItem().text(),
        "over_it": [f"{type(w).__name__} {w.windowTitle()}" for w in over]
        + [w.objectName() for w in tour if w.isVisible()],
    }


def artist_hint() -> str:
    """What the empty field of Plex artist items says."""

    from PySide6.QtWidgets import QLineEdit

    from beatneat.ui import review_messages as words

    field = QLineEdit()
    field.setPlaceholderText(words.PLEX_ARTISTS_NAMES_HINT())
    return field.placeholderText()


def rehearse(data: Path, *, low: bool) -> int:
    seen: dict[str, Any] = {}

    def opened(shown: Any) -> None:
        from PySide6.QtCore import QTimer

        def look() -> None:
            try:
                seen.update(first_look(shown), artist_hint=artist_hint())
                shown.grab().save(str(data / "logs" / "window.png"))
            except Exception:
                seen["error"] = traceback.format_exc()
            shown.close()

        QTimer.singleShot(8000, shown, look)

    code = window.run(low=low, window=True, opened=opened)
    (data / "logs" / "rehearsal.json").write_text(json.dumps(seen | {"code": code}))
    return code


def main() -> int:
    data = isolation.active().data
    log = (data / "logs" / "rehearsal.txt").open("w", encoding="utf-8", buffering=1)
    with log, contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        try:
            return rehearse(data, low="--usual-rights" not in sys.argv)
        except Exception:
            traceback.print_exc()
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
