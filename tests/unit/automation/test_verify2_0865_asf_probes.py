"""0.8.65 second verification of "Apply safety": probes that fail on the trial merge.

* **A start after the share went away.** An Apply whose backup step failed while its file could
  not be read either (the share stopped answering) is recorded as needing recovery, with an
  ``after`` checkpoint it never reached. At the next start the recheck of that Apply records its
  intent and then an outcome without that checkpoint, which the journal's guard refuses
  (``file transaction identity changed``). The whole start-up recovery fails there, at this
  start and at every later one, although the file holds exactly its original bytes.
* **Undo in place.** Undo checks the file once (its safety copy must hold exactly what Apply
  wrote), then copies the original out of the backup, records two journal entries and only then
  puts the original back, without looking at the file again. A program that saves the file in
  between loses its work without a word. Apply looks again right before it promotes; Undo, which
  the batch Undo now runs for every file of a stopped batch, must too.
* **A refused Apply's staged copy.** An Apply refused because the file changed after staging
  leaves its staged copy (a whole audio file with the new tags, under a hidden name) beside the
  song; nothing lists it and no start removes it.

Synthetic files only.
"""

from __future__ import annotations

import errno
import os
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.automation.test_v0863_rolled_back_approvals import _library

from beatneat.application import file_recovery, filesystem_safety
from beatneat.application import metadata_mutation as mutation
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.service import AutomationService
from beatneat.db.file_transaction_repository import FileTransactionEventStore


@pytest.fixture(autouse=True)
def _portable_verified_delete(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use native recovery where supported. Only simulate removal on other platforms."""
    from beatneat.application.filesystem_safety import removes_verified_files

    if removes_verified_files():
        return

    def remove(path: Path, verifier: Callable[[int], bool]) -> bool:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            if not verifier(descriptor):
                return False
            path.unlink()
            return True
        finally:
            os.close(descriptor)

    monkeypatch.setattr(filesystem_safety, "remove_verified_file_by_handle", remove)
    monkeypatch.setattr(file_recovery, "remove_verified_file_by_handle", remove)


def _in_place(service: AutomationService, selections: list[dict[str, str]]) -> tuple[Path, Any]:
    """The one file and a run of its Apply that writes it where it is."""

    service.update_settings({"path_update_mode": "keep_current"})
    path = Path(selections[0]["path"])
    candidate = selections[0]["candidate_id"]
    preview = service.preview_review_apply(path, candidate)

    def apply() -> dict[str, Any]:
        return service.execute_review_apply(
            path,
            candidate,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
            synchronize_plex=False,
        )

    return path, apply


def _another_program_saves(path: Path) -> bytes:
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 0x5A
    path.write_bytes(bytes(data))
    return bytes(data)


def test_probe_a_start_after_the_share_went_away_at_the_backup_closes_the_apply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "share-away-at-backup", 1)
    with closing(service):
        path, apply = _in_place(service, selections)
        original = path.read_bytes()

        def away(*args: Any, **kwargs: Any) -> Any:
            raise OSError(errno.ENOENT, "The network path was not found")

        with monkeypatch.context() as patch:
            # The share stops answering when the backup is about to be made: the backup fails,
            # and the rollback cannot read the file to prove that nothing was written (it
            # answers False for any file-system error).
            patch.setattr(mutation, "_create_or_reuse_verified_backup", away)
            patch.setattr(mutation, "_rollback_apply", lambda **kwargs: False)
            with pytest.raises(Exception):  # noqa: B017 - any refusal of the Apply
                apply()

        # The share answers again. Nothing was written.
        assert path.read_bytes() == original
        with service.session_factory() as session:
            (operation_id,) = session.execute(
                text(
                    "SELECT DISTINCT operation_id FROM file_transaction_events "
                    "WHERE transaction_kind = 'file_apply'"
                )
            ).scalars()

        recover_media_transactions(service.session_factory)  # the next start
        recover_media_transactions(service.session_factory)  # and the one after it

        events = FileTransactionEventStore(service.session_factory).load_transaction(operation_id)
        assert events[-1].event_type == "RECOVERED_NOT_PROMOTED"
        assert path.read_bytes() == original


def test_probe_an_undo_in_place_never_replaces_what_another_program_saved_meanwhile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "undo-save-meanwhile", 1)
    with closing(service):
        path, apply = _in_place(service, selections)
        applied = apply()
        copy = mutation._durable_copy
        copies = 0
        saved = b""

        def durable_copy(source: Path, target: Path, *args: Any, **kwargs: Any) -> Any:
            nonlocal copies, saved
            copies += 1
            if copies == 2:
                # Undo has checked the file (its safety copy holds what Apply wrote) and now
                # copies the original out of the backup. Another program saves the file.
                saved = _another_program_saves(path)
            return copy(source, target, *args, **kwargs)

        monkeypatch.setattr(mutation, "_durable_copy", durable_copy)
        refusal: Exception | None = None
        try:
            service.undo_review_apply(str(applied["operation_id"]))
        except Exception as error:
            refusal = error

        assert saved, "the other program's save never happened: the probe no longer fits"
        assert path.read_bytes() == saved, (
            "Undo replaced a file another program saved after Undo's own check"
        )
        assert refusal is not None


def test_probe_an_apply_refused_because_the_file_changed_leaves_no_copy_beside_the_song(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "refused-staged-copy", 1)
    with closing(service):
        path, apply = _in_place(service, selections)
        stage = mutation.stage_id3_copy

        def stage_copy(*args: Any, **kwargs: Any) -> Any:
            _another_program_saves(path)  # after Apply's first check, before it promotes
            return stage(*args, **kwargs)

        monkeypatch.setattr(mutation, "stage_id3_copy", stage_copy)
        with pytest.raises(Exception, match="changed"):
            apply()
        recover_media_transactions(service.session_factory)  # the next start

        beside = sorted(item.name for item in path.parent.iterdir() if item.name != path.name)
        assert beside == []
