"""Recreate a backup for Undo from old tags, embedded covers and unchanged song bytes.

Every write captures a verified original first. Only a committed, projected write
may exchange that copy for a proven reconstruction.

The journal supplies both identities and every path. The history record supplies only
bytes, never write authority. If we cannot prove a compact reversal, keep the copy.
"""

from __future__ import annotations

import base64
import hashlib
import os
import zlib
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path
from uuid import uuid4

from sqlalchemy import LargeBinary, cast, delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application import exact_files
from beatneat.application.artwork_mutation import ArtworkMutationExecutor, ArtworkMutationReceipt
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationReceipt,
    _assert_no_reparse_components,
    receipt_from_event,
    require_undo_backup,
    require_undo_target,
)
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import AppSettingModel, ArtworkTransactionEventModel
from beatneat.media_reads import read_slot
from beatneat.ui import messages_review as run_words

HISTORY_PREFIX = "review.tags."
_MAX = 8 * 1024**2
_BLOCK = 128 * 1024


type Write = MetadataMutationReceipt | ArtworkMutationReceipt


def _original(receipt: Write) -> str:
    if isinstance(receipt, ArtworkMutationReceipt):
        return receipt.before.sha256
    return receipt.before.sha256_hex


def _target(receipt: Write) -> Path:
    if isinstance(receipt, ArtworkMutationReceipt):
        return receipt.source_path
    return receipt.target_path


def remember(sessions: sessionmaker[Session], receipt: Write) -> bool:
    """Keep a changed prefix only when the remaining bytes prove an exact reversal."""
    before, after = receipt.before, receipt.after
    old, new = receipt.backup_path, _target(receipt)
    try:
        _assert_no_reparse_components(old)
        _assert_no_reparse_components(new)
        with read_slot(), old.open("rb") as original, new.open("rb") as written:
            # Locate the common suffix without loading the song into memory.
            old_size, new_size = before.size_bytes, after.size_bytes
            shared = 0
            while count := min(_BLOCK, old_size - shared, new_size - shared):
                original.seek(old_size - shared - count)
                written.seek(new_size - shared - count)
                a, b = original.read(count), written.read(count)
                if len(a) != count or len(b) != count:
                    return False
                if a != b:
                    shared += next(i for i in range(count) if a[-1 - i] != b[-1 - i])
                    break
                shared += count
            if not shared or old_size - shared > _MAX:
                return False
            original.seek(0)
            prefix = original.read(old_size - shared)
            check = hashlib.sha256(prefix)
            written.seek(new_size - shared)
            while block := written.read(_BLOCK):
                check.update(block)
            if check.hexdigest() != _original(receipt):
                return False
        value = base64.b64encode(zlib.compress(prefix)).decode("ascii")
        with sessions.begin() as session:
            key = HISTORY_PREFIX + receipt.operation_id
            # A resumed write may have stopped between saving the proof and releasing
            # the copy. Never overwrite a different history for the same operation.
            existing = session.get(AppSettingModel, key)
            if existing is not None:
                return existing.value == value
            session.add(
                AppSettingModel(
                    key=key,
                    value=value,
                    updated_at=datetime.now(UTC),
                )
            )
        return True
    except OSError:
        return False


def finish_tag_writes(
    sessions: sessionmaker[Session],
    receipts: Iterable[MetadataMutationReceipt],
    *,
    history: bool,
) -> None:
    """After projection, release only copies we can reproduce exactly for Undo."""
    from beatneat.application.backup_policy import (
        full_backups_are_on,
        release_after_write,
        requires_review_backup,
    )

    if not history or full_backups_are_on(sessions):
        return
    for receipt in receipts:
        if not requires_review_backup(receipt.manifest) and remember(sessions, receipt):
            release_after_write(receipt, receipt.backup_path.parent.parent)


def history_bytes(sessions: sessionmaker[Session]) -> int:
    """Stored payload bytes, separate from folder usage and SQLite page overhead."""
    with sessions() as session:
        return int(
            session.scalar(
                select(func.sum(func.length(cast(AppSettingModel.value, LargeBinary)))).where(
                    AppSettingModel.key.startswith(HISTORY_PREFIX)
                )
            )
            or 0
        )


def recorded(sessions: sessionmaker[Session], operations: Iterable[str]) -> frozenset[str]:
    """Those of these writes whose earlier tags are in the history."""
    found: set[str] = set()
    with sessions() as session:
        for some in batched(operations, 500):
            found.update(
                session.scalars(
                    select(AppSettingModel.key).where(
                        AppSettingModel.key.in_([HISTORY_PREFIX + operation for operation in some])
                    )
                )
            )
    return frozenset(key.removeprefix(HISTORY_PREFIX) for key in found)


def forget_undone(sessions: sessionmaker[Session], members: Iterable[str] | None = None) -> None:
    """Retire only the history of a committed Undo, never an open group's recovery data."""
    from beatneat.db.bulk_write_runs import BulkWriteRuns
    from beatneat.db.pending_file_recovery import open_group_members

    if members is None:
        with sessions() as session:
            members = [
                key.removeprefix(HISTORY_PREFIX)
                for key in session.scalars(
                    select(AppSettingModel.key).where(
                        AppSettingModel.key.startswith(HISTORY_PREFIX)
                    )
                )
            ]
    ids = list(members)
    restored = BulkWriteRuns(sessions).undone_operations(ids)
    event = ArtworkTransactionEventModel
    with sessions() as session:
        for group in batched(set(ids) - restored, 500):
            restored.update(
                parent
                for parent in session.scalars(
                    select(event.parent_operation_id).where(
                        event.parent_operation_id.in_(group),
                        event.transaction_kind == "artwork_undo",
                        event.event_type.in_(("COMMITTED", "RECOVERED_COMMITTED")),
                    )
                )
                if parent is not None
            )
    if restored:
        with sessions.begin() as session:
            for group in batched(restored - open_group_members(sessions), 500):
                session.execute(
                    delete(AppSettingModel).where(
                        AppSettingModel.key.in_([HISTORY_PREFIX + op for op in group])
                    )
                )


def can_go_back(
    sessions: sessionmaker[Session], receipts: Iterable[MetadataMutationReceipt]
) -> bool:
    """Whether each of these songs is as its Apply left it, with its copy or its history."""
    written = tuple(receipts)
    known = recorded(sessions, (receipt.operation_id for receipt in written))
    try:
        for receipt in written:
            require_undo_target(receipt)
            if receipt.operation_id not in known or receipt.backup_path.exists():
                require_undo_backup(receipt)
    except (MetadataMutationError, OSError):
        return False
    return True


def _restore(receipt: Write, encoded: str) -> os.stat_result:
    before, after = receipt.before, receipt.after
    target, backup = _target(receipt), receipt.backup_path
    if isinstance(receipt, ArtworkMutationReceipt):
        if backup.parent.name != receipt.operation_id or backup.name != target.name:
            raise ValueError(run_words.RUN_NAMES_CHANGED.text)
        ArtworkMutationExecutor.require_undo_source(receipt)
    else:
        if backup != receipt.manifest.backup_path or target != receipt.manifest.target_path:
            raise ValueError(run_words.RUN_NAMES_CHANGED.text)
        require_undo_target(receipt)
    incomplete = run_words.RUN_TAGS_INCOMPLETE.text
    try:
        reader = zlib.decompressobj()
        prefix = reader.decompress(base64.b64decode(encoded, validate=True), _MAX + 1)
    except (ValueError, zlib.error, TypeError) as error:
        raise ValueError(incomplete) from error
    offset = after.size_bytes - before.size_bytes + len(prefix)
    if (
        not reader.eof
        or reader.unused_data
        or len(prefix) > _MAX
        or not 0 <= offset < after.size_bytes
    ):
        raise ValueError(incomplete)
    # Reject corrupt history before creating even a staging file. The promotion
    # verifies the finished copy independently in case the source changes meanwhile.
    _assert_no_reparse_components(target)
    check = hashlib.sha256(prefix)
    with read_slot(), target.open("rb") as source:
        source.seek(offset)
        while block := source.read(_BLOCK):
            check.update(block)
    if check.hexdigest() != _original(receipt):
        raise ValueError(incomplete)
    _assert_no_reparse_components(backup)
    backup.parent.mkdir(exist_ok=True)
    _assert_no_reparse_components(backup)
    stage = backup.with_name(uuid4().hex + ".tmp")
    with read_slot(), target.open("rb") as source, stage.open("xb") as output:
        output.write(prefix)
        source.seek(offset)
        while block := source.read(_BLOCK):
            output.write(block)
        output.flush()
        os.fsync(output.fileno())
        made = os.fstat(output.fileno())
    exact_files.move(
        stage, backup, (before.size_bytes, _original(receipt)), approved=made, require_object=True
    )
    return made


def _rebuild(sessions: sessionmaker[Session], receipt: Write) -> os.stat_result | None:
    if receipt.backup_path.exists():
        return None
    with sessions() as session:
        record = session.get(AppSettingModel, HISTORY_PREFIX + receipt.operation_id)
        if record is None:
            return None
        encoded = record.value
    return _restore(receipt, encoded)


def _retire(receipt: Write, made: os.stat_result) -> None:
    expected = receipt.before.size_bytes, _original(receipt)
    if exact_files.named_content(receipt.source_path) == expected:
        exact_files.retire(receipt.backup_path, expected, approved=made, require_object=True)


@contextmanager
def recovered_cover(
    sessions: sessionmaker[Session], receipt: ArtworkMutationReceipt
) -> Iterator[None]:
    """Use the committed artwork journal and the same verified reconstruction as tags."""
    made = _rebuild(sessions, receipt)
    yield
    # History stays until the Undo projection commits, also after a restart.
    if made is not None:
        _retire(receipt, made)


@contextmanager
def recovered_part(sessions: sessionmaker[Session], child: str, *, single: bool) -> Iterator[None]:
    """Only reconstruct absent copies belonging to the journaled child, one part at a time."""
    ids: list[str] = [child]
    if not single:
        events = BulkFileTransactionEventStore(sessions).load_transaction(child)
        members = events[-1].payload.get("member_operation_ids") if events else None
        ids = [str(item) for item in members] if isinstance(members, list) else []
    with recovered_members(sessions, ids):
        yield


@contextmanager
def recovered_members(sessions: sessionmaker[Session], ids: list[str]) -> Iterator[None]:
    """Restore only recorded histories. Covered members still need their verified copies."""
    known = recorded(sessions, ids)
    store = FileTransactionEventStore(sessions)
    created = []
    for member in ids:
        if member not in known:
            continue
        journal = store.load_transaction(member)
        if not journal or journal[-1].event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}:
            raise ValueError(run_words.RUN_CHECK_LAST.text)
        receipt = receipt_from_event(journal[-1], verify_current_files=False)
        if (made := _rebuild(sessions, receipt)) is not None:
            created.append((receipt, made))
    yield
    if known:
        forget_undone(sessions, known)
    for receipt, made in created:
        _retire(receipt, made)
