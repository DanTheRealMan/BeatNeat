"""A bulk tool's run in chunks, and its one Undo (0.8.23, migration 0085).

Every long job can be paused, stopped and continued. The bulk tools wrote
up to 256 files as one metadata transaction, so they could only be stopped before they started.
Run with stop hooks (``is_cancelled``: an operation run, a desktop job with Stop), they write in
chunks (``IsolatedMetadataWriter.write_isolating``): each chunk is its own isolating bulk
transaction with its own receipt, and a Stop ends the run between two chunks.

* ``chunked_write`` gives ``write_isolating`` the stop hook and a recorder that stores each
  written chunk in ``bulk_write_runs`` under the run's id (nothing for a direct, synchronous
  call, which stays one transaction exactly as before);
* ``chunk_fields`` is what a tool's result adds: every chunk's receipt (``bulk_operation_ids``,
  ``chunks``), the run's ``chunk_run_id`` and, for a stopped run, ``cancelled`` and what is left;
* ``undo_run`` is **one action, one Undo**: given any chunk's id, it reverses every chunk of the
  run, newest first, through the tool's own single-chunk Undo, skips settled chunks
  and explicitly unavailable transactions, stops at other refusals and
  says which chunks were undone and which were not. A write that was not chunked is undone as
  before.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import uuid4

from beatneat.application.playlists_left import playlists_left_in
from beatneat.db.bulk_write_runs import BulkWriteRuns

from .isolated_writes import STOPPED_REASON, WriteOutcome


def chunked_write(
    service: Any, provider: str, is_cancelled: Callable[[], bool] | None
) -> dict[str, Any]:
    """``write_isolating``'s keyword arguments for a run with stop hooks (empty without)."""

    if is_cancelled is None:
        return {}
    runs = BulkWriteRuns(service.session_factory)
    run_id = uuid4().hex

    def record(position: int, chunk: dict[str, Any]) -> None:
        operation = chunk.get("bulk_operation_id") or next(
            iter(chunk.get("file_operation_ids") or []), None
        )
        if operation:
            runs.record(
                run_id=run_id,
                position=position,
                chunk_operation_id=str(operation),
                provider=provider,
                file_count=int(chunk.get("file_count") or 1),
            )
            chunk["chunk_run_id"] = run_id

    return {"is_cancelled": is_cancelled, "on_chunk": record}


def chunk_fields(outcome: WriteOutcome) -> dict[str, Any]:
    """A chunked run's fields for the tool's result (empty for a write that was not chunked)."""

    written = outcome.written
    if "chunks" not in written:
        return {}
    chunks = list(written.get("chunks") or [])
    run_id = next(
        (str(chunk["chunk_run_id"]) for chunk in chunks if chunk.get("chunk_run_id")), None
    )
    fields: dict[str, Any] = {
        "bulk_operation_ids": list(written.get("bulk_operation_ids") or []),
        "chunks": [
            {key: chunk.get(key) for key in ("position", "bulk_operation_id", "file_count")}
            for chunk in chunks
        ],
        "chunk_run_id": run_id,
    }
    if outcome.stopped:
        left = [item for item in outcome.not_written if item.get("reason") == STOPPED_REASON]
        fields.update(cancelled=True, stopped=True, remaining_count=len(left))
    return fields


def undo_run(
    service: Any,
    operation_id: str,
    undo_chunk: Callable[[str], dict[str, Any]],
    *,
    progress: Callable[[int, int, str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    unavailable: Callable[[str, Exception], list[dict[str, str]] | None] | None = None,
) -> dict[str, Any] | None:
    """Undo every chunk of the run ``operation_id`` belongs to, newest first (None: it is not a
    chunk of a run; undo it as before)."""

    runs = BulkWriteRuns(service.session_factory)
    run_id = runs.run_of(operation_id)
    if run_id is None:
        return None
    chunks = runs.chunks(run_id)
    already = runs.undone_chunks(run_id)
    left_out: list[dict[str, str]] = []
    undone: list[str] = []
    not_undone: list[str] = []
    results: list[dict[str, Any]] = []
    refusal: str | None = None
    total = sum(chunk.file_count for chunk in chunks)
    done = sum(chunk.file_count for chunk in chunks if chunk.chunk_operation_id in already)
    stopped = False
    if progress:
        progress(done, total, "Checking tag backups")
    for chunk in reversed(chunks):
        if chunk.chunk_operation_id in already:
            continue
        if not stopped and refusal is None and is_cancelled:
            stopped = is_cancelled()
        if stopped or refusal is not None:
            not_undone.append(chunk.chunk_operation_id)
            continue
        try:
            results.append(undo_chunk(chunk.chunk_operation_id))
            undone.append(chunk.chunk_operation_id)
        except Exception as exc:
            not_undone.append(chunk.chunk_operation_id)
            rows = unavailable(chunk.chunk_operation_id, exc) if unavailable else None
            if rows:
                left_out.extend(rows)
            else:
                refusal = str(exc) or type(exc).__name__
        if refusal is None:
            done += chunk.file_count
            if progress:
                progress(done, total, "Checking tag backups")
    if not undone and not not_undone and already:
        raise ValueError("This entire edit was already undone.")
    if not stopped and not undone and (refusal is not None or not left_out):
        raise ValueError(f"Undo refused: {refusal}")
    restored = [path for item in results for path in item.get("restored", []) or []]
    return {
        "operation_id": operation_id,
        "chunk_run_id": run_id,
        "kind": "run",
        "status": "cancelled"
        if stopped
        else "completed"
        if not not_undone
        else "partial"
        if undone
        else "refused",
        **({"cancelled": True} if stopped else {}),
        "chunks_undone": undone,
        "chunks_not_undone": not_undone,
        "refusal": refusal,
        "restored_count": sum(int(item.get("restored_count", 0) or 0) for item in results),
        "restored": restored,
        **playlists_left_in(results),
        "chunk_results": results,
        **({"already_undone": sorted(already)} if already else {}),
        **({"left_out": left_out, "left_out_count": len(left_out)} if left_out else {}),
    }


__all__ = ["chunk_fields", "chunked_write", "undo_run"]
