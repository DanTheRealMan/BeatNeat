"""The append-only journal of MPEG Layer II files under ``.mp3`` names (0.7.97, part B).

Migration ``0078_mp2_conversions_agent_matches`` creates ``mp2_container_events``; its insert guard
must agree with :data:`MP2_CONTAINER_SPEC` (the generic :class:`RepairJournal` validates every
transition before the insert too). One entry per file ``library.mp2_in_mp3.execute`` converts to
a real MP3 or renames to ``.mp2`` (ruling dj); the scope is the file's path as it was.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.plex_repair_journal import JournalEntry, JournalSpec, RepairJournal


def last_audio_repair(factory: sessionmaker[Session], path: Path) -> JournalEntry | None:
    """The latest repair activity at this path, including an Undo or failed attempt."""
    with factory() as session:
        identifier = session.scalar(
            text(
                "SELECT repair_id FROM audio_repair_events "
                "WHERE source_path = :path ORDER BY sequence DESC LIMIT 1"
            ),
            {"path": str(path)},
        )
    return RepairJournal(factory, AUDIO_REPAIR_SPEC).entry(identifier) if identifier else None


# 0.8.64 (migration ``0165_repair_receipt_pending``): an original kept in recovery after a
# promotion collision (the new file could not take the name and the original could not go back)
# journals why with a second ``ORIGINAL_RECOVERED``; the entry stays open for Undo.
KEPT_IN_RECOVERY: Final = ("ORIGINAL_RECOVERED", "ORIGINAL_RECOVERED")

MP2_CONTAINER_SPEC: Final = JournalSpec(
    table="mp2_container_events",
    entry_column="conversion_id",
    scope_column="source_path",
    scope_chars=4096,
    event_types=frozenset(
        {
            "STARTED",
            "STAGED",
            "ORIGINAL_RECOVERED",
            "CONVERTED",
            "RENAMED",
            "FAILED",
            "UNDONE",
            "UNDO_FAILED",
        }
    ),
    transitions=frozenset(
        {
            ("STARTED", "STAGED"),
            ("STARTED", "RENAMED"),
            ("STARTED", "FAILED"),
            ("STAGED", "ORIGINAL_RECOVERED"),
            ("STAGED", "FAILED"),
            ("ORIGINAL_RECOVERED", "CONVERTED"),
            ("ORIGINAL_RECOVERED", "FAILED"),
            ("ORIGINAL_RECOVERED", "UNDONE"),
            KEPT_IN_RECOVERY,
            ("CONVERTED", "UNDONE"),
            ("CONVERTED", "UNDO_FAILED"),
            ("RENAMED", "UNDONE"),
            ("RENAMED", "UNDO_FAILED"),
            ("UNDO_FAILED", "UNDONE"),
            ("UNDO_FAILED", "UNDO_FAILED"),
        }
    ),
    terminal=frozenset({"FAILED", "UNDONE"}),
    label="MP2 container",
)

# 0.8.1 (migration ``0081_poster_riff_repairs``): one entry per file whose MPEG audio
# sat in a RIFF/WAVE container under an ``.mp3`` name (``library.riff_wrapped_mp3.execute``); the
# scope is the file's path. ``STARTED`` -> ``STAGED`` (the plain MP3 remuxed and verified) ->
# ``ORIGINAL_RECOVERED`` (the original in managed recovery) -> ``REPAIRED`` (promoted), or
# ``FAILED``; ``REPAIRED`` / an interrupted ``ORIGINAL_RECOVERED`` -> ``UNDONE`` / ``UNDO_FAILED``.
RIFF_MP3_REPAIR_SPEC: Final = JournalSpec(
    table="riff_mp3_repair_events",
    entry_column="repair_id",
    scope_column="source_path",
    scope_chars=4096,
    event_types=frozenset(
        {
            "STARTED",
            "STAGED",
            "ORIGINAL_RECOVERED",
            "REPAIRED",
            "FAILED",
            "UNDONE",
            "UNDO_FAILED",
        }
    ),
    transitions=frozenset(
        {
            ("STARTED", "STAGED"),
            ("STARTED", "FAILED"),
            ("STAGED", "ORIGINAL_RECOVERED"),
            ("STAGED", "FAILED"),
            ("ORIGINAL_RECOVERED", "REPAIRED"),
            ("ORIGINAL_RECOVERED", "FAILED"),
            ("ORIGINAL_RECOVERED", "UNDONE"),
            ("ORIGINAL_RECOVERED", "UNDO_FAILED"),
            KEPT_IN_RECOVERY,
            ("REPAIRED", "UNDONE"),
            ("REPAIRED", "UNDO_FAILED"),
            ("UNDO_FAILED", "UNDONE"),
            ("UNDO_FAILED", "UNDO_FAILED"),
        }
    ),
    terminal=frozenset({"FAILED", "UNDONE"}),
    label="RIFF MP3 repair",
)

# 0.8.x (unreleased; migration ``0089_audio_repair_journal``): one entry per file a lossless
# audio repair rewrote: the MP3 duration header (``audio.repair_duration_header.execute``), the
# FLAC rebuild (``audio.rebuild_flac.execute``) or the audio taken from a backup copy
# (``audio.replace_from_backup.execute``); the STARTED event's details name the ``kind``. The
# scope is the file's path; the states are the RIFF repair's.
AUDIO_REPAIR_SPEC: Final = JournalSpec(
    table="audio_repair_events",
    entry_column="repair_id",
    scope_column="source_path",
    scope_chars=4096,
    event_types=RIFF_MP3_REPAIR_SPEC.event_types,
    transitions=RIFF_MP3_REPAIR_SPEC.transitions,
    terminal=frozenset({"FAILED", "UNDONE"}),
    label="audio repair",
)

__all__ = ["AUDIO_REPAIR_SPEC", "KEPT_IN_RECOVERY", "MP2_CONTAINER_SPEC", "RIFF_MP3_REPAIR_SPEC"]
