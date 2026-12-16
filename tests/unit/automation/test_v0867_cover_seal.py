"""Only an explicit history-only confirmation allows releasing an Apply's cover backup."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest

from beatneat.application import saved_cover_marks as marks
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService


@pytest.mark.parametrize("choice", ["missing", "false", 0, None, True, False])
def test_older_or_unreadable_cover_promise_keeps_the_backup(tmp_path: Path, choice: object) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-legacy-seal")
    with closing(AutomationService.open(seed.app_paths)) as service:
        with service.session_factory.begin() as session:
            marks.seal(
                session,
                candidate_id=seed.candidate_id,
                sha256="c" * 64,
                confirmation_id="d" * 64,
                operation_id="apply-a",
            )
            entries = marks._read(session, marks.SEALS_KEY)
            entry = entries[seed.candidate_id]
            entry.pop("backup_retained", None)
            if choice != "missing":
                entry["backup_retained"] = choice
            marks._write(session, marks.SEALS_KEY, entries)
        with service.session_factory() as session:
            restored = marks.seal_of(session, seed.candidate_id)
            assert restored is not None
            assert restored.backup_retained is (choice is not False)
