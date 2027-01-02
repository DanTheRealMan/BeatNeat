"""A BeatNeat that ends while it splits an album or undoes the split: a process of its own, which
kills itself at one step (``test_v0913_split_goes_on``). Nothing of it runs after that."""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from pathlib import Path

from tests.unit.automation.conversion_kill_child import STEPS as CONVERSION_STEPS
from tests.unit.automation.conversion_kill_child import Steps, _always, end_at

from beatneat.application import companion_removal, split_album_writer
from beatneat.automation.service import AutomationService
from beatneat.automation.split_album_operations import SplitAlbumOperations
from beatneat.db.plex_repair_journal import NewJournalEvent, RepairJournal
from beatneat.platform_paths import AppPaths


def _proofs(_journal: RepairJournal, events: Sequence[NewJournalEvent]) -> bool:
    """The proofs of all songs, which are noted together."""

    return {event.event_type for event in events} == {"STAGED"}


STEPS: Steps = {
    **CONVERSION_STEPS,
    "all songs are checked": (RepairJournal, "append_many", True, _proofs),
    "all proofs are noted": (RepairJournal, "append_many", False, _proofs),
    "a song is cut": (split_album_writer, "cut_song", False, _always),
    "the Library knows the songs": (SplitAlbumOperations, "_register", False, _always),
    "the big file is away": (AutomationService, "_delete_library_file", False, _always),
    "the sheet is copied": (companion_removal, "_copy_from_stable_handle", False, _always),
    "the sheet is away": (companion_removal, "_remove_verified_source", False, _always),
}


def main(folder: str, step: str, nth: str, operation: str, asked: str) -> None:
    service = AutomationService.open(AppPaths.from_base(Path(folder)))
    end_at(step, int(nth), STEPS)
    run = service.invoke(operation, json.loads(asked))
    done = service.get_operation_run(run["run_id"], wait_seconds=60)
    raise SystemExit(f"{step}: the operation ended without it: {str(done)[:1500]}")


if __name__ == "__main__":
    main(*sys.argv[1:])
