"""Classical tag encodings used by verified staged writers."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, cast

from mutagen.id3 import MVIN, MVNM, TXXX

from beatneat.audio.formats import media_format_for_path
from beatneat.domain.classical_tags import ClassicalTags

COMMENT_FIELDS = {
    "WORK": "classical_work",
    "MOVEMENTNAME": "classical_movement_name",
    "MOVEMENT": "classical_movement_number",
}
MP4_FIELDS = {
    "\N{COPYRIGHT SIGN}wrk": "classical_work",
    "\N{COPYRIGHT SIGN}mvn": "classical_movement_name",
    "\N{COPYRIGHT SIGN}mvi": "classical_movement_number",
}
ID3_FIELDS = {"MVNM": "classical_movement_name", "MVIN": "classical_movement_number"}
_WRITABLE_FORMATS = frozenset({"mp3", "mp2", "mp4", "flac", "ogg", "opus", "ape"})


def supports_classical_write(path: Path) -> bool:
    """Recognize only containers that verify the three staged classical values."""
    media_format = media_format_for_path(path)
    return media_format is not None and media_format.key in _WRITABLE_FORMATS


def comment_values(values: ClassicalTags) -> dict[str, str]:
    return {
        "WORK": values.work,
        "MOVEMENTNAME": values.movement_name,
        "MOVEMENT": str(values.movement_number),
    }


def mp4_values(values: ClassicalTags) -> dict[str, list[str] | list[int]]:
    return {
        "\N{COPYRIGHT SIGN}wrk": [values.work],
        "\N{COPYRIGHT SIGN}mvn": [values.movement_name],
        "\N{COPYRIGHT SIGN}mvi": [values.movement_number],
    }


def id3_work_frames(tags: Any) -> list[Any]:
    return [frame for frame in tags.getall("TXXX") if frame.desc.casefold() == "work"]


def apply_id3_classical_tags(tags: Any, values: ClassicalTags) -> str:
    """Replace the planned fields and keep an existing MVIN movement total exactly."""
    mvin = str(values.movement_number)
    previous = tags.get("MVIN")
    if previous is not None:
        text = previous.text
        match = re.fullmatch(r"[0-9]+(?:/([0-9]+))?", str(text[0])) if len(text) == 1 else None
        if match is None:
            raise ValueError("The existing ID3 movement number or total is ambiguous.")
        total = match.group(1)
        if total is not None:
            if int(total) < values.movement_number:
                raise ValueError("The planned movement number exceeds the existing movement total.")
            mvin = f"{mvin}/{total}"
    for frame in id3_work_frames(tags):
        del tags[frame.HashKey]
    tags.add(cast(Any, TXXX)(encoding=1, desc="WORK", text=[values.work]))
    tags.add(cast(Any, MVNM)(encoding=1, text=[values.movement_name]))
    tags.add(cast(Any, MVIN)(encoding=1, text=[mvin]))
    return mvin


def id3_classical_tags_written(tags: Any, values: ClassicalTags, mvin: str) -> bool:
    work = id3_work_frames(tags)
    return (
        len(work) == 1
        and work[0].desc == "WORK"
        and work[0].text == [values.work]
        and getattr(tags.get("MVNM"), "text", None) == [values.movement_name]
        and getattr(tags.get("MVIN"), "text", None) == [mvin]
    )
