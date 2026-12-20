"""0.8.65 (ASF3): three old faults of the write path, fixed before 0.8.65 ships.

* **H1, start-up recovery after a share outage.** An Apply that stops while its files do not
  answer (the share went away) cannot roll back then, so it is recorded as needing recovery.
  0.8.65's stop message says "restart BeatNeat to run it, or use Reconcile inventory in
  Activity". Both now close it once the files answer and the song is exactly its original:
  stopped at the backup, between the staged copy and the promotion, and right after a move's
  promotion. A journal 0.8.64 left in that state is closed at the first start of 0.8.65, and a
  transaction that cannot be closed never stops the others: it is named, and recovery goes on.
* **M1, Undo in place.** It looks at the file again before it replaces it, without another
  read while the file's id, size and time are unchanged (the probe of the second verification
  covers the refusal).
* **L1, a refused Apply's staged copy.** It goes into the recovery folder with a receipt, never
  deleted outright; a copy 0.8.64 left beside a song is moved there at the next start.

Synthetic files only.
"""

from __future__ import annotations

import errno
import json
import os
import sys
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.automation.test_v0863_rolled_back_approvals import _library

from beatneat.application import file_recovery, filesystem_safety
from beatneat.application import metadata_mutation as mutation
from beatneat.application.file_recovery import recover_file_transactions
from beatneat.application.interrupted_stage import INTERRUPTED_STAGE_FOLDER, RECEIPT_NAME
from beatneat.application.recovery_memo import RecoveryMemo
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.service import AutomationService
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.ui.app import unclosed_changes_message

_AWAY = "The network path was not found"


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


def _away(*args: Any, **kwargs: Any) -> Any:
    raise OSError(errno.ENOENT, _AWAY)


def _apply_one(service: AutomationService, selection: dict[str, str]) -> dict[str, Any]:
    path = Path(selection["path"])
    preview = service.preview_review_apply(path, selection["candidate_id"])
    return service.execute_review_apply(
        path,
        selection["candidate_id"],
        confirmation_id=str(preview["confirmation_id"]),
        source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
        synchronize_plex=False,
    )


def _stop_while_away(
    service: AutomationService,
    selection: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    where: str,
) -> tuple[str, Exception]:
    """One Apply that stops at ``where`` while the share does not answer; it cannot roll back."""

    path = Path(selection["path"])
    service.update_settings(
        {"path_update_mode": "standardized" if where == "moved" else "keep_current"}
    )
    with monkeypatch.context() as patch:
        # The rollback cannot read the files either (it answers False for any such error).
        patch.setattr(mutation, "_rollback_apply", lambda **kwargs: False)
        if where == "backup":
            patch.setattr(mutation, "_create_or_reuse_verified_backup", _away)
        elif where == "staged":
            # The staged copy is written; the promotion fails, and so does removing the copy.
            patch.setattr(mutation, "_replace_current_path_with_retry", _away)
            patch.setattr(
                mutation, "_remove_operation_stage", lambda staged, created, expected: False
            )
        else:
            # A move: the new name is published, then the share goes away.
            fsync = mutation._fsync_file

            def fsync_target(target: Path) -> None:
                if target != path and target.name != path.name and not target.name.startswith("."):
                    raise OSError(errno.ENOENT, _AWAY)
                fsync(target)

            patch.setattr(mutation, "_fsync_file", fsync_target)
            patch.setattr(
                mutation, "_remove_operation_stage", lambda staged, created, expected: False
            )
        with pytest.raises(Exception) as raised:
            _apply_one(service, selection)
    with service.session_factory() as session:
        (operation_id,) = session.execute(
            text(
                "SELECT DISTINCT operation_id FROM file_transaction_events "
                "WHERE transaction_kind = 'file_apply'"
            )
        ).scalars()
    return operation_id, raised.value


def _events(service: AutomationService, operation_id: str) -> list[str]:
    store = FileTransactionEventStore(service.session_factory)
    return [event.event_type for event in store.load_transaction(operation_id)]


def _beside(path: Path) -> list[str]:
    """The files in the song's folder and below it, other than the song (a move's empty
    artist folder is no file)."""

    return sorted(
        item.relative_to(path.parent).as_posix()
        for item in path.parent.rglob("*")
        if item.is_file() and item != path
    )


def _receipt(tmp_path: Path, operation_id: str) -> dict[str, Any]:
    (found,) = tmp_path.rglob(f"{INTERRUPTED_STAGE_FOLDER}/{operation_id}/{RECEIPT_NAME}")
    return json.loads(found.read_text(encoding="utf-8"))


@pytest.mark.parametrize("where", ["backup", "staged", "moved"])
def test_the_next_start_closes_an_apply_an_outage_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    service, selections = _library(tmp_path, f"outage-{where}", 1)
    with closing(service):
        path = Path(selections[0]["path"])
        original = path.read_bytes()
        operation_id, stopped = _stop_while_away(service, selections[0], monkeypatch, where)

        # The journal says it needs recovery, so the window's stop says "The file needs
        # recovery: restart BeatNeat to run it, then review Activity"
        # (ui/review_apply_controller.plain_file_failure). The next start does run it.
        assert isinstance(stopped, mutation.MetadataMutationError)
        assert _events(service, operation_id)[-1] == "RECOVERY_REQUIRED"
        assert path.read_bytes() == original
        if where != "backup":
            assert _beside(path), "the outage leaves the copy this Apply prepared"

        summary = recover_media_transactions(service.session_factory)  # the next start

        assert summary.file_failures == ()
        assert _events(service, operation_id)[-1] == "RECOVERED_NOT_PROMOTED"
        assert path.read_bytes() == original
        assert _beside(path) == []  # no staged copy, and no written copy at a new name
        settled = len(_events(service, operation_id))
        recover_media_transactions(service.session_factory)  # and the one after it
        assert len(_events(service, operation_id)) == settled


@pytest.mark.parametrize("where", ["backup", "staged", "moved"])
def test_reconcile_inventory_closes_an_apply_an_outage_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    service, selections = _library(tmp_path, f"reconcile-{where}", 1)
    with closing(service):
        path = Path(selections[0]["path"])
        original = path.read_bytes()
        operation_id, _stopped = _stop_while_away(service, selections[0], monkeypatch, where)

        (item,) = [
            item
            for item in service.recovery_attention()["items"]
            if item["operation_id"] == operation_id
        ]
        assert "reconcile_inventory" in item["resolution_options"]
        result = service.reconcile_recovery_attention([operation_id])

        assert result["reconciled"] == 1, result
        assert _events(service, operation_id)[-1] == "RECOVERED_NOT_PROMOTED"
        assert path.read_bytes() == original
        assert _beside(path) == []


def test_a_stopped_apply_s_copy_goes_to_the_recovery_folder_and_it_applies_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "outage-staged-again", 1)
    with closing(service):
        path = Path(selections[0]["path"])
        operation_id, _stopped = _stop_while_away(service, selections[0], monkeypatch, "staged")
        (left,) = _beside(path)
        written = (path.parent / left).read_bytes()

        recover_media_transactions(service.session_factory)

        receipt = _receipt(tmp_path, operation_id)
        kept = Path(receipt["disposal"]["recovery_path"])
        assert kept.parent.name == operation_id
        assert kept.read_bytes() == written  # moved, never deleted outright
        assert receipt["disposal"]["reason"] == "staged_copy_of_stopped_apply"

        _apply_one(service, selections[0])  # the approval stays: it applies again
        assert path.read_bytes() == written


@pytest.mark.parametrize("how", ["start", "reconcile"])
def test_a_bulk_apply_an_outage_stopped_is_closed_as_its_message_says(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    service, selections = _library(tmp_path, f"outage-bulk-{how}", 3)
    with closing(service):
        service.update_settings({"path_update_mode": "keep_current"})
        originals = [Path(selection["path"]).read_bytes() for selection in selections]
        preview = service.preview_bulk_review_apply(selections)
        backup = mutation._create_or_reuse_verified_backup
        calls = 0

        def away_at_the_second(*args: Any, **kwargs: Any) -> Any:
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError(errno.ENOENT, _AWAY)
            return backup(*args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(mutation, "_create_or_reuse_verified_backup", away_at_the_second)
            patch.setattr(mutation, "_rollback_apply", lambda **kwargs: False)
            with pytest.raises(Exception, match="Bulk Apply stopped") as raised:
                service.execute_bulk_review_apply(
                    selections,
                    confirmation_id=str(preview["confirmation_id"]),
                    source_removal_confirmation_id=preview["source_removal_confirmation_id"],
                    synchronize_plex=False,
                )
        assert (
            "That file needs recovery: restart BeatNeat to run it, or use Reconcile "
            "inventory in Activity." in str(raised.value)
        )
        stopped = Path(selections[1]["path"])
        assert stopped.read_bytes() == originals[1]
        listed = service.recovery_attention()["items"]
        assert listed, "the file and its batch need recovery"

        if how == "start":
            summary = recover_media_transactions(service.session_factory)
            assert summary.file_failures == ()
        else:
            # The file's row offers Reconcile inventory; its batch's row does once the file is
            # settled, and selecting both closes both at once.
            (file_item,) = [item for item in listed if item["category"] == "file"]
            assert "reconcile_inventory" in file_item["resolution_options"]
            result = service.reconcile_recovery_attention([item["operation_id"] for item in listed])
            assert result["blocked"] == 0 and result["review_required"] == 0, result

        # Both the file and its batch are closed; the file is exactly its original.
        assert service.recovery_attention()["items"] == []
        assert stopped.read_bytes() == originals[1]


def test_a_journal_0864_left_after_the_outage_is_closed_at_the_first_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "left-by-0864", 1)
    with closing(service):
        path = Path(selections[0]["path"])
        original = path.read_bytes()
        operation_id, _stopped = _stop_while_away(service, selections[0], monkeypatch, "backup")
        store = FileTransactionEventStore(service.session_factory)
        latest = store.load_transaction(operation_id)[-1]
        # What every start of 0.8.64 left: the recheck's RECOVERY_INTENT, whose outcome the
        # journal refused ("file transaction identity changed").
        store.append(
            operation_id=operation_id,
            parent_operation_id=latest.parent_operation_id,
            transaction_kind=latest.transaction_kind,
            event_type="RECOVERY_INTENT",
            payload=latest.payload,
        )

        summary = recover_media_transactions(service.session_factory)  # 0.8.65's first start

        assert summary.file_failures == ()
        assert _events(service, operation_id)[-1] == "RECOVERED_NOT_PROMOTED"
        assert path.read_bytes() == original
        assert service.recovery_attention()["items"] == []


def test_one_change_that_cannot_be_closed_never_stops_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "one-of-two", 2)
    with closing(service):
        first, _stopped = _stop_while_away(service, selections[0], monkeypatch, "backup")
        store = FileTransactionEventStore(service.session_factory)
        second_path = Path(selections[1]["path"])
        with monkeypatch.context() as patch:
            patch.setattr(mutation, "_rollback_apply", lambda **kwargs: False)
            patch.setattr(mutation, "_create_or_reuse_verified_backup", _away)
            with pytest.raises(Exception):  # noqa: B017 - the second file stops too
                _apply_one(service, selections[1])
        with service.session_factory() as session:
            second = next(
                operation_id
                for operation_id in session.execute(
                    text(
                        "SELECT DISTINCT operation_id FROM file_transaction_events "
                        "WHERE transaction_kind = 'file_apply'"
                    )
                ).scalars()
                if operation_id != first
            )
        append = FileTransactionEventStore.append

        def refuse_the_first(self: FileTransactionEventStore, **kwargs: Any) -> Any:
            if kwargs["operation_id"] == first and kwargs["event_type"] != "RECOVERY_INTENT":
                raise ValueError("file transaction identity changed")
            return append(self, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(FileTransactionEventStore, "append", refuse_the_first)
            summary = recover_file_transactions(store)

        (failure,) = summary.failed
        assert failure.operation_id == first
        assert failure.name == Path(selections[0]["path"]).name
        assert "identity changed" in failure.reason
        assert _events(service, second)[-1] == "RECOVERED_NOT_PROMOTED"
        assert second_path.exists()
        listed = {item["operation_id"] for item in service.recovery_attention()["items"]}
        assert first in listed  # it stays in Activity

        recover_file_transactions(store)  # the next start, without the fault
        assert _events(service, first)[-1] == "RECOVERED_NOT_PROMOTED"


def test_an_undo_in_place_reads_an_unchanged_file_no_extra_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "undo-no-extra-read", 1)
    with closing(service):
        service.update_settings({"path_update_mode": "keep_current"})
        path = Path(selections[0]["path"])
        original = path.read_bytes()
        applied = _apply_one(service, selections[0])
        identity = mutation._identity
        checks = 0
        reads_by_checks = 0

        def counted(candidate: Path) -> Any:
            nonlocal reads_by_checks
            if sys._getframe(1).f_code.co_name == "_holds_checked":
                reads_by_checks += 1
            return identity(candidate)

        holds_checked = mutation._holds_checked

        def counted_check(*args: Any) -> Any:
            nonlocal checks
            checks += 1
            return holds_checked(*args)

        monkeypatch.setattr(mutation, "_identity", counted)
        monkeypatch.setattr(mutation, "_holds_checked", counted_check)
        service.undo_review_apply(str(applied["operation_id"]))

        assert path.read_bytes() == original
        # The file is looked at twice (after the staged original, right before the replace),
        # and neither look reads it: the safety copy's hash stands while the file's id, size
        # and time are unchanged.
        assert checks == 2
        assert reads_by_checks == 0


def test_a_refused_apply_s_staged_copy_goes_to_the_recovery_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "refused-copy-kept", 1)
    with closing(service):
        service.update_settings({"path_update_mode": "keep_current"})
        path = Path(selections[0]["path"])
        stage = mutation.stage_id3_copy
        staged_bytes: list[bytes] = []

        def stage_copy(source: Path, staged: Path, *args: Any, **kwargs: Any) -> Any:
            data = bytearray(path.read_bytes())
            data[len(data) // 2] ^= 0x5A
            path.write_bytes(bytes(data))  # another program saves the song meanwhile
            result = stage(source, staged, *args, **kwargs)
            staged_bytes.append(staged.read_bytes())
            return result

        monkeypatch.setattr(mutation, "stage_id3_copy", stage_copy)
        with pytest.raises(Exception, match="changed"):
            _apply_one(service, selections[0])

        assert _beside(path) == []
        with service.session_factory() as session:
            (operation_id,) = session.execute(
                text("SELECT operation_id FROM file_transaction_events WHERE event_type='ABORTED'")
            ).scalars()
        receipt = _receipt(tmp_path, operation_id)
        assert receipt["disposal"]["reason"] == "staged_copy_of_refused_apply"
        assert Path(receipt["disposal"]["recovery_path"]).read_bytes() == staged_bytes[0]


def test_a_staged_copy_a_refused_apply_of_0864_left_is_moved_at_the_next_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "refused-copy-0864", 1)
    with closing(service):
        service.update_settings({"path_update_mode": "keep_current"})
        path = Path(selections[0]["path"])
        stage = mutation.stage_id3_copy

        def stage_copy(*args: Any, **kwargs: Any) -> Any:
            data = bytearray(path.read_bytes())
            data[len(data) // 2] ^= 0x5A
            path.write_bytes(bytes(data))
            return stage(*args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(mutation, "stage_id3_copy", stage_copy)
            # As 0.8.64 refused it: the copy stays beside the song.
            patch.setattr(mutation, "set_aside_refused_stage", lambda *args: False)
            with pytest.raises(Exception, match="changed"):
                _apply_one(service, selections[0])
        (left,) = _beside(path)
        assert left.startswith(".")
        memo = RecoveryMemo(tmp_path / "recovery-judgments-v1.json")

        recover_file_transactions(FileTransactionEventStore(service.session_factory), memo=memo)
        memo.save()

        assert _beside(path) == []
        looked = 0
        validated = file_recovery._validated_payload

        def counted(event: Any) -> Any:
            nonlocal looked
            looked += 1
            return validated(event)

        monkeypatch.setattr(file_recovery, "_validated_payload", counted)
        recover_file_transactions(
            FileTransactionEventStore(service.session_factory),
            memo=RecoveryMemo(tmp_path / "recovery-judgments-v1.json"),
        )
        assert looked == 0  # a refused Apply looked at once is not looked at again


def test_the_start_up_notice_names_the_changes_it_could_not_close() -> None:
    assert unclosed_changes_message(("A Song.mp3",)) == (
        "BeatNeat could not close the interrupted change of A Song.mp3. It stays in "
        "Activity, and the next start tries again; every other interrupted change was recovered."
    )
    message = unclosed_changes_message(tuple(f"{index}.mp3" for index in range(5)))
    assert message.startswith(
        "BeatNeat could not close the interrupted changes of 0.mp3, 1.mp3, 2.mp3 and 2 more. "
        "They stay in Activity"
    )


def _mp3_with_genre(path: Path, genre: str) -> Path:
    from mutagen.id3 import ID3, TCON, TIT2, TPE1

    from beatneat.audio.synthetic_media import mpeg_frames

    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Song"]))
    tags.add(TPE1(encoding=3, text=["Artist"]))
    tags.add(TCON(encoding=3, text=[genre]))
    tags.save(path, v2_version=3)
    with path.open("ab") as stream:
        stream.write(mpeg_frames(layer=3))
    return path


@pytest.mark.parametrize("genre", ["(255)", "(12)", "(RX)", "80"])
def test_an_old_id3v1_genre_code_is_left_out_before_the_write_and_named(
    tmp_path: Path, genre: str
) -> None:
    """0.8.65 (ASF3, item 5): about one synthetic file in 200 stopped a batch with "The staged
    copy failed managed-tag verification". Its approved genre was "(255)", an old ID3v1 genre
    code: written as it is, the tag library reads it back as "Unknown", so the staged copy can
    never verify. The seed proposes such junk genres; a genre typed in Review or sent by a
    catalog can be one too. The preview's write rehearsal (run for every Bulk Apply member
    before the batch starts) now finds it, so the file is left out and named; nothing is
    written."""

    from beatneat.application.write_readiness import staging_refusal
    from beatneat.audio.id3_writer import ManagedID3Values, stage_id3_copy

    source = _mp3_with_genre(tmp_path / "Song.mp3", "Rock")
    before = source.read_bytes()
    values = ManagedID3Values(
        title="Song",
        artist="Artist",
        album_artist=None,
        album=None,
        track_number=None,
        track_total=None,
        disc_number=None,
        disc_total=None,
        date=None,
        genre=genre,
    )

    refusal = staging_refusal(source, values)

    assert refusal is not None
    assert refusal.cause == "value_translated_on_save"
    assert refusal.field == "genre"
    assert refusal.message.startswith(f'Its genre "{genre}" is an old ID3v1 genre code')
    assert "Choose a genre for it in Review" in refusal.message
    assert source.read_bytes() == before
    # The writer still refuses it on its own (it never writes the file).
    with pytest.raises(mutation.ID3WriteError, match="managed-tag verification"):
        stage_id3_copy(source, tmp_path / ".Song.stage.mp3", values)
    assert source.read_bytes() == before


def test_a_plain_genre_still_rehearses_clean(tmp_path: Path) -> None:
    from beatneat.application.write_readiness import staging_refusal
    from beatneat.audio.id3_writer import ManagedID3Values

    source = _mp3_with_genre(tmp_path / "Song.mp3", "Rock")
    values = ManagedID3Values(
        title="New Title",
        artist="Artist",
        album_artist="Artist",
        album="Album",
        track_number=1,
        track_total=9,
        disc_number=1,
        disc_total=1,
        date="1990",
        genre="Unknown",
    )

    assert staging_refusal(source, values) is None
