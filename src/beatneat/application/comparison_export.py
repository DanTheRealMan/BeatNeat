"""Save a desktop result filter as a new CSV. Never accepts a remote destination option."""

from __future__ import annotations

import csv
import os
from collections.abc import Callable
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Final

_FIELDS: Final = ("path", "result", "comparison", "source", "recorded_at", "checked_at")


def csv_cell(value: str | None) -> str:
    value = value or ""
    if value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def save_list(target: Path, page: Callable[[str | None], dict[str, Any]]) -> int:
    """Fetch one bounded page at a time. Publish only a complete new file."""
    if (
        target.suffix.lower() != ".csv"
        or ":" in target.name
        or not target.is_absolute()
        or target.is_reserved()
    ):
        raise ValueError("Choose a new CSV file.")
    if target.exists():
        raise FileExistsError(target)
    partial: Path | None = None
    count = 0
    try:
        with NamedTemporaryFile(
            "w",
            encoding="utf-8-sig",
            newline="",
            dir=target.parent,
            suffix=".partial",
            delete=False,
        ) as stream:
            partial = Path(stream.name)
            writer = csv.writer(stream)
            writer.writerow(_FIELDS)
            after = None
            while True:
                rows = page(after)
                for row in rows["items"]:
                    writer.writerow(csv_cell(row.get(name)) for name in _FIELDS)
                    count += 1
                after = rows["next"]
                if after is None:
                    break
        if os.name == "nt":
            partial.rename(target)  # Windows rename refuses an existing destination.
            partial = None
        else:
            os.link(partial, target)
        return count
    finally:
        if partial is not None:
            partial.unlink(missing_ok=True)
