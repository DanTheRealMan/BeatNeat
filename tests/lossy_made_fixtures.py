"""Conversions written straight into the journal, without FFmpeg (0.9.9)."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any
from uuid import uuid4

from beatneat.application.audio_origins import flac_stream
from beatneat.db.engine import SessionFactory
from beatneat.db.format_conversion_repository import FORMAT_CONVERSION_SPEC
from beatneat.db.plex_repair_journal import NewJournalEvent, RepairJournal


def journal_conversion(
    factory: SessionFactory,
    source: Path,
    target: Path,
    *,
    lossy: bool = True,
    marked: bool = True,
    kbps: float = 320.0,
    codec: str = "mp3",
) -> str:
    """The finished conversion of ``source`` to ``target`` as BeatNeat records it. ``marked``:
    with the marks a conversion leaves since 0.9.9."""

    journal, entry = RepairJournal(factory, FORMAT_CONVERSION_SPEC), uuid4().hex
    data, made = source.read_bytes(), target.read_bytes()
    begun = {
        "target": str(target),
        "source_bytes": {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()},
    }
    done: dict[str, Any] = {
        "size": len(made),
        "sha256": hashlib.sha256(made).hexdigest(),
        "modified_time_ns": target.stat().st_mtime_ns,
        "verification": "duration_and_fingerprint" if lossy else "decoded_samples",
    }
    if marked:
        if lossy:
            done["made_from"] = {
                "codec": codec,
                "bitrate_kbps": kbps,
                "bitrate_mode": "cbr",
                "sample_rate": 44_100,
            }
        if (stream := flac_stream(target)) is not None:
            done["stream_md5"], done["stream_seconds"] = stream
    for event, details in (("STARTED", begun), ("STAGED", done), ("COMMITTED", done)):
        journal.append(NewJournalEvent(entry, event, entry, str(source), event.title(), details))
    return entry


def undo_conversion(factory: SessionFactory, entry: str, source: Path) -> None:
    journal = RepairJournal(factory, FORMAT_CONVERSION_SPEC)
    for event in ("UNDO_STARTED", "UNDONE"):
        journal.append(NewJournalEvent(entry, event, entry, str(source), event.title(), {}))
