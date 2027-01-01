"""A plugin run: one contribution over a scope of tracks, batch by batch, then ``finish``.

The plugin side of a run (plugins that propose, phase 4). Run dispatch (phase 5, part 2:
``automation/plugin_runs``, ``library.plugins.run``) calls :meth:`PluginRun.run` from an
operation run with the shared Start, Pause, Continue and Cancel controls and the "X of Y tracks
done · N% · time left" progress:

* the scope is planned into batches once (:func:`plan_batches`): 50 tracks at a time, or, for a
  contribution that asks for ``batch = "album"``, one album at a time (an album of more than 50
  tracks in parts), each batch telling the plugin the run, its place in it and its album;
* one plugin session serves the whole run; each batch is admitted afresh
  (``application/plugin_host.run_batch``), and after the last one ``finish`` is called (again
  for each page of a report, ``finish_page``);
* the host keeps what the run found: findings and evidence go, with their tracks' paths, to the
  run's own ``outputs.jsonl``; a report's table, when the plugin may write reports, to a CSV and
  a JSON file the host writes (never the plugin), journaled ``report_written``;
* **Pause and Continue.** Between batches the run asks ``should_pause``; when it says so the
  session is closed (the plugin host's memory freed) and the run returns ``paused`` with its
  checkpoint (the next batch, the plan's digest, how far ``outputs.jsonl`` reached), which it
  also hands ``save_checkpoint`` when it starts and after every batch. Continuing with that
  checkpoint starts a new session at the next batch: no batch is repeated or skipped, and
  outputs written after the checkpoint are cut away first. What a plugin must keep across
  batches it keeps in its store (a new session has no memory of the last). A dispatched run
  freezes its plan in the run's folder (:func:`write_plan`, ``plan.json``) and continues with
  exactly that plan (``plan``), whatever changed in the Library meanwhile;
* **the writer.** ``writes_allowed`` says whether this process may still write the database (a
  closing window, or the writer moved): asked before each batch, at each batch's commit, before
  every journal and at the finish's commit, a "no" keeps nothing of that batch (or of the
  finish) and pauses the run by itself (``stop_reason`` ``writer_unavailable``), so Continue
  goes on with it;
* **one durable step per batch** (T0994). A batch's findings and evidence are written to
  ``outputs.jsonl`` (and flushed) before its commit, and its receipt (``plugin_run_batches``:
  how far the outputs hold it, its counts) is written in the commit's own transaction, with
  its proposals, evidence, store writes and journals (``application/plugin_host.BatchLedger``).
  Before it starts the plugin a run reads the receipts after its saved place: a batch whose
  commit landed is counted and skipped, never sent again, even when the run's saved place was
  not yet stored, and lines no receipt covers are cut away. The finish is one step too: its
  pages' store writes are held, and they, its journals, the report's publication (decided with
  the plugin's record and grants inside that transaction) and the run's finish receipt are kept
  together (``plugin_host.commit_finish``); the report files are staged before and put in place
  after, and a run that finds its finish receipt puts staged files in place and completes;
* **the planned records** (T0994). Each planned slot names the library record it was planned
  for; a slot whose path now names another record (or none) is not sent, is counted done and
  is shown as skipped, and what the plugin sends for a track is kept only while the track is
  still the record and file its view was made from.

Nothing here runs on the GUI thread.
"""

from __future__ import annotations

import contextlib
import csv
import hashlib
import io
import json
import os
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, cast

from sqlalchemy import select

from beatneat.application.plugin_broker import PluginBroker
from beatneat.application.plugin_host import (
    MAX_BATCH_TRACKS,
    BatchLedger,
    BatchReport,
    FinishReport,
    PluginWritesClosed,
    admit_batch,
    commit_finish,
    finish_page,
    journal_failure,
    run_batch,
    runtime_plugin,
)
from beatneat.application.plugin_proposals import CHANGED_DURING_BATCH, plugin_limits
from beatneat.application.plugin_runtime import (
    Deadline,
    FailureKind,
    PluginBatchFailed,
    PluginRuntime,
    PluginRuntimeUnavailable,
    PluginSession,
    RuntimeLimits,
)
from beatneat.application.plugin_trust import TrustAuthority
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plugin_repository import BatchReceipt, InstalledPlugin, PluginRepository
from beatneat.db.repositories import normalize_path
from beatneat.domain.plugin_manifest import (
    BatchKind,
    PluginManifestError,
    grants_from_document,
    manifest_from_document,
)
from beatneat.domain.plugin_outputs import (
    MAX_REPORT_BYTES,
    MAX_REPORT_ROWS,
    Cell,
    validate_options,
)
from beatneat.providers.http import HttpTransport

OUTPUTS_NAME: Final = "outputs.jsonl"
# A dispatched run's frozen plan, beside its outputs.
PLAN_NAME: Final = "plan.json"
CHECKPOINT_SCHEMA: Final = 1
# The run paused itself because its process may no longer write (runs.SELF_PAUSE_REASONS).
WRITER_UNAVAILABLE: Final = "writer_unavailable"
# A report is asked for at most this many pages.
MAX_REPORT_PAGES: Final = 1_000
# A CSV cell (a column header too) that a spreadsheet would read as a formula, once it trims the
# leading white space, or that starts with a control character, is written as text (a leading ').
_FORMULA_STARTS: Final = ("=", "+", "-", "@", "\uff1d", "\uff0b", "\uff0d", "\uff20")
_CONTROL_STARTS: Final = ("\t", "\r", "\n")


class PluginRunRefused(ValueError):
    """A run this host will not start or continue, in plain words."""


@dataclass(frozen=True, slots=True)
class PlannedBatch:
    """One batch of a run's plan: its tracks, for an album batch its album, and (T0994) the
    library record each track was planned for."""

    paths: tuple[Path, ...]
    album: Mapping[str, int] | None = None
    ids: tuple[int, ...] | None = None

    def document(self) -> list[Any]:
        document: list[Any] = [
            [str(path) for path in self.paths],
            dict(self.album) if self.album else None,
        ]
        if self.ids is not None:
            document.append(list(self.ids))
        return document


def _rows(session_factory: SessionFactory, paths: Sequence[Path]) -> list[InventoryRecordModel]:
    seen: set[str] = set()
    ordered: list[str] = []
    for path in paths:
        key = normalize_path(path)
        if key not in seen:
            seen.add(key)
            ordered.append(key)
    found: dict[str, InventoryRecordModel] = {}
    with session_factory() as session:
        for start in range(0, len(ordered), 500):
            chunk = ordered[start : start + 500]
            for record in session.scalars(
                select(InventoryRecordModel).where(InventoryRecordModel.normalized_path.in_(chunk))
            ):
                found[record.normalized_path] = record
    return [found[key] for key in ordered if key in found]


def plan_batches(
    session_factory: SessionFactory, paths: Sequence[Path], batch: BatchKind = "tracks"
) -> list[PlannedBatch]:
    """The run's batches for the tracks of ``paths`` in the library (others are left out):
    50 tracks at a time in the order given, or one album at a time in the order its first track
    comes, sorted by disc, track and path, an album of more than 50 tracks in parts."""

    records = _rows(session_factory, paths)
    if batch == "tracks":
        return [
            PlannedBatch(
                tuple(Path(record.path) for record in records[start : start + 50]),
                ids=tuple(int(record.id) for record in records[start : start + 50]),
            )
            for start in range(0, len(records), MAX_BATCH_TRACKS)
        ]
    groups: dict[tuple[str, str], list[InventoryRecordModel]] = {}
    for record in records:
        artist = (record.album_artist or record.artist or "").strip().casefold()
        album = (record.album or "").strip().casefold()
        key = (artist, album) if album else ("", record.normalized_path)
        groups.setdefault(key, []).append(record)
    planned: list[PlannedBatch] = []
    for members in groups.values():
        members.sort(
            key=lambda item: (item.disc_number or 0, item.track_number or 0, item.normalized_path)
        )
        parts = (len(members) + MAX_BATCH_TRACKS - 1) // MAX_BATCH_TRACKS
        for part in range(parts):
            chunk = members[part * MAX_BATCH_TRACKS : (part + 1) * MAX_BATCH_TRACKS]
            planned.append(
                PlannedBatch(
                    tuple(Path(item.path) for item in chunk),
                    {"tracks": len(members), "part": part + 1, "parts": parts},
                    tuple(int(item.id) for item in chunk),
                )
            )
    return planned


def write_plan(folder: Path, plan: Sequence[PlannedBatch]) -> Path:
    """Freeze a run's plan in its folder (``plan.json``, new or replaced whole)."""

    folder.mkdir(parents=True, exist_ok=True)
    path = folder / PLAN_NAME
    staging = path.with_suffix(path.suffix + ".writing")
    data = json.dumps([item.document() for item in plan], ensure_ascii=False)
    staging.write_bytes(data.encode("utf-8"))
    os.replace(staging, path)
    return path


def read_plan(folder: Path) -> list[PlannedBatch]:
    """A run's frozen plan (:class:`PluginRunRefused` when it is missing or unreadable)."""

    try:
        document = json.loads((folder / PLAN_NAME).read_text(encoding="utf-8"))
        plan = [
            PlannedBatch(
                tuple(Path(str(path)) for path in item[0]),
                None
                if item[1] is None
                else {str(key): int(value) for key, value in item[1].items()},
                tuple(int(value) for value in item[2]) if len(item) > 2 else None,
            )
            for item in document
        ]
    except (OSError, ValueError, TypeError, AttributeError, IndexError) as exc:
        raise PluginRunRefused(
            "The run's saved list of tracks is missing or unreadable; start the run again."
        ) from exc
    if any(
        not 1 <= len(item.paths) <= MAX_BATCH_TRACKS
        or (item.ids is not None and len(item.ids) != len(item.paths))
        for item in plan
    ):
        raise PluginRunRefused("The run's saved list of tracks is unreadable; start it again.")
    return plan


def plan_digest(plan: Sequence[PlannedBatch]) -> str:
    text = json.dumps([item.document() for item in plan], separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def formula_like(text: str) -> bool:
    """Whether a spreadsheet could read ``text`` as a formula (or it starts with a control)."""

    return text.startswith(_CONTROL_STARTS) or text.lstrip().startswith(_FORMULA_STARTS)


def _csv_cell(value: Cell) -> Cell:
    if isinstance(value, str) and formula_like(value):
        return "'" + value
    return value


def _number(cell: str) -> bool:
    """A number the report sent (a spreadsheet reads ``-5`` as a number, not a formula)."""

    try:
        float(cell)
    except ValueError:
        return False
    return cell == cell.strip()


def verify_csv(data: str, columns: int, rows: int) -> None:
    """The finished CSV read back: the header and every row, each of ``columns`` cells, and no
    cell a spreadsheet would run (:class:`PluginRunRefused` otherwise)."""

    read = list(csv.reader(io.StringIO(data, newline="")))
    if len(read) != rows + 1 or any(len(row) != columns for row in read):
        raise PluginRunRefused("The report's CSV did not read back whole; it was not saved.")
    for row in read:
        for cell in row:
            if formula_like(cell) and not _number(cell):
                raise PluginRunRefused(
                    "The report's CSV holds a cell a spreadsheet would run; it was not saved."
                )


@dataclass(slots=True)
class _Tally:
    batches: int = 0
    tracks: int = 0
    proposals: int = 0
    findings: int = 0
    evidence: int = 0
    failed: list[dict[str, Any]] = field(default_factory=list)
    refused_outputs: int = 0
    # T0994: planned slots counted done without being sent (their record is gone or replaced).
    skipped: int = 0

    def document(self) -> dict[str, Any]:
        return {
            "batches": self.batches,
            "tracks": self.tracks,
            "proposals": self.proposals,
            "findings": self.findings,
            "evidence": self.evidence,
            "failed": list(self.failed),
            "refused_outputs": self.refused_outputs,
            "skipped": self.skipped,
        }

    @classmethod
    def of(cls, saved: Mapping[str, Any]) -> _Tally:
        return cls(
            batches=int(saved.get("batches", 0)),
            tracks=int(saved.get("tracks", 0)),
            proposals=int(saved.get("proposals", 0)),
            findings=int(saved.get("findings", 0)),
            evidence=int(saved.get("evidence", 0)),
            failed=list(saved.get("failed", [])),
            refused_outputs=int(saved.get("refused_outputs", 0)),
            skipped=int(saved.get("skipped", 0)),
        )

    def add(self, index: int, receipt: Mapping[str, Any]) -> None:
        """One finished batch's counts (its receipt, or its report as the receipt holds it)."""

        self.batches = index + 1
        self.tracks += int(receipt.get("tracks", 0))
        self.skipped += int(receipt.get("skipped", 0))
        self.proposals += int(receipt.get("proposals", 0))
        self.findings += int(receipt.get("findings", 0))
        self.evidence += int(receipt.get("evidence", 0))
        self.refused_outputs += int(receipt.get("refused_outputs", 0))
        if receipt.get("failed"):
            self.failed.append(
                {"batch": index + 1, "kind": receipt["failed"], "reason": receipt.get("reason")}
            )


def skipped_note(skipped: int) -> str:
    """The progress line's note for planned tracks no longer in the Library."""

    if not skipped:
        return ""
    return f"{skipped:,} {'track' if skipped == 1 else 'tracks'} skipped: no longer in the Library"


class PluginRun:
    """One contribution of one installed plugin over a scope of tracks."""

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        plugin_id: str,
        contribution: str,
        runtime: PluginRuntime,
        settings: Callable[[], UserSettings],
        output_folder: Path,
        trust: TrustAuthority | None = None,
        transport: HttpTransport | None = None,
        clock: Callable[[], datetime] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._plugin_id = plugin_id
        self._contribution = contribution
        self._runtime = runtime
        self._settings = settings
        self._output_folder = output_folder
        self._trust = trust or TrustAuthority()
        self._transport = transport
        self._clock = clock or (lambda: datetime.now(UTC))
        self._progress = progress

    # -- the run -----------------------------------------------------------------------------

    def run(
        self,
        paths: Sequence[Path],
        *,
        run_id: str,
        options: Mapping[str, Any] | None = None,
        checkpoint: Mapping[str, Any] | None = None,
        should_pause: Callable[[], bool] | None = None,
        save_checkpoint: Callable[[dict[str, Any]], None] | None = None,
        plan: Sequence[PlannedBatch] | None = None,
        writes_allowed: Callable[[], bool] | None = None,
        recover: bool = False,
    ) -> dict[str, Any]:
        """Run (or, with ``checkpoint``, continue) the contribution over ``paths``, or over
        ``plan`` when it is given (a dispatched run's frozen plan; ``paths`` is then unused).
        The batches the run's receipts say finished are counted and never sent again.
        ``recover`` (a dispatched run's Continue without a saved place) completes a run whose
        finish was kept; otherwise a finished run id is refused."""

        settings = self._settings()
        plugin = admit_batch(self._session_factory, self._plugin_id, settings, self._trust)
        try:
            manifest = manifest_from_document(plugin.manifest)
        except PluginManifestError as exc:
            raise PluginRunRefused("The installed plugin's record is unreadable.") from exc
        contribution = next(
            (item for item in manifest.contributions if item.key == self._contribution), None
        )
        if contribution is None:
            raise PluginRunRefused("This plugin has no such contribution.")
        try:
            chosen = validate_options(contribution, options)
        except PluginManifestError as exc:
            raise PluginRunRefused(str(exc)) from exc
        if plan is None:
            plan = plan_batches(self._session_factory, paths, contribution.batch)
        plan = list(plan)
        digest = plan_digest(plan)
        folder = self._output_folder / run_id
        outputs = folder / OUTPUTS_NAME
        total_tracks = sum(len(item.paths) for item in plan)
        start, offset, tally, finished = self._resume(
            checkpoint, run_id, digest, chosen, outputs, len(plan), recover
        )
        if finished is not None:
            # The finish was kept before this process stopped: put its staged files in place.
            return self._finished(run_id, plan, tally, total_tracks, folder, finished)
        folder.mkdir(parents=True, exist_ok=True)
        with outputs.open("ab") as handle:
            handle.truncate(offset)  # lines no receipt covers were never committed
        install = Path(plugin.install_path or "")
        broker = PluginBroker(
            self._session_factory,
            plugin=plugin,
            transport=self._transport,
            clock=self._clock,
        )
        if save_checkpoint is not None:
            # Saved before the first batch too, so a run paused at once continues with its plan.
            save_checkpoint(self._checkpoint(run_id, digest, chosen, start, offset, tally))
        self._report_progress(tally, total_tracks)

        def paused(index: int, reason: str | None = None) -> dict[str, Any]:
            held = self._checkpoint(run_id, digest, chosen, index, offset, tally)
            if reason is not None and save_checkpoint is not None:
                save_checkpoint(held)
            result = self._result("paused", run_id, plan, tally, total_tracks, held)
            if reason is not None:
                result.update(paused=True, stop_reason=reason)
            return result

        session = self._open(plugin, broker, install, settings)
        try:
            for index in range(start, len(plan)):
                if should_pause is not None and should_pause():
                    return paused(index)
                if writes_allowed is not None and not writes_allowed():
                    return paused(index, WRITER_UNAVAILABLE)
                batch = plan[index]
                ledger = BatchLedger(
                    run_id=run_id, index=index, outputs=outputs, start=offset, plan=digest
                )
                try:
                    report = self._batch(
                        plugin,
                        batch,
                        index,
                        len(plan),
                        session,
                        broker,
                        install,
                        run_id,
                        chosen,
                        writes_allowed,
                        ledger,
                    )
                except PluginWritesClosed:
                    return paused(index, WRITER_UNAVAILABLE)
                offset = ledger.end
                tally.add(
                    index,
                    {
                        "tracks": report.slots,
                        "skipped": report.skipped,
                        "proposals": report.proposals.recorded,
                        "findings": len(report.findings),
                        "evidence": len(report.evidence),
                        "refused_outputs": report.refused_outputs,
                        "failed": report.failed,
                        "reason": report.failure,
                    },
                )
                if save_checkpoint is not None:
                    save_checkpoint(
                        self._checkpoint(run_id, digest, chosen, index + 1, offset, tally)
                    )
                self._report_progress(tally, total_tracks)
            if writes_allowed is not None and not writes_allowed():
                return paused(len(plan), WRITER_UNAVAILABLE)
            finish_ledger = BatchLedger(
                run_id=run_id, index=len(plan), outputs=outputs, start=offset, plan=digest
            )
            try:
                report_document = self._finish(
                    plugin,
                    contribution.kind,
                    session,
                    broker,
                    install,
                    run_id,
                    chosen,
                    folder,
                    finish_ledger,
                    tally,
                    writes_allowed,
                )
            except PluginWritesClosed:
                return paused(len(plan), WRITER_UNAVAILABLE)
        finally:
            session.close()
        result = self._result("completed", run_id, plan, tally, total_tracks, None)
        result["report"] = report_document
        return result

    def _report_progress(self, tally: _Tally, total_tracks: int) -> None:
        if self._progress is not None:
            self._progress(tally.tracks, total_tracks, skipped_note(tally.skipped))

    # -- the pieces ------------------------------------------------------------------------

    def _batch(
        self,
        plugin: Any,
        batch: PlannedBatch,
        index: int,
        count: int,
        session: PluginSession,
        broker: PluginBroker,
        install: Path,
        run_id: str,
        options: Mapping[str, Any],
        writes_allowed: Callable[[], bool] | None,
        ledger: BatchLedger,
    ) -> BatchReport:
        return run_batch(
            self._session_factory,
            plugin=plugin,
            contribution=self._contribution,
            paths=batch.paths,
            runtime=self._runtime,
            settings=self._settings,
            run_id=run_id,
            folder=install,
            options=options,
            transport=self._transport,
            clock=self._clock,
            session=session,
            broker=broker,
            trust=self._trust,
            context={
                "run": run_id,
                "batch": {"index": index + 1, "count": count},
                **({"album": dict(batch.album)} if batch.album else {}),
            },
            writes_allowed=writes_allowed,
            ids=batch.ids,
            ledger=ledger,
        )

    def _resume(
        self,
        checkpoint: Mapping[str, Any] | None,
        run_id: str,
        digest: str,
        options: Mapping[str, Any],
        outputs: Path,
        batches: int,
        recover: bool = False,
    ) -> tuple[int, int, _Tally, BatchReceipt | None]:
        """Where the run goes on: its saved place, moved on past every batch whose receipt
        landed after it (T0994). The fourth value is the finish's receipt, when it landed."""

        if checkpoint is None:
            start, offset, tally = 0, 0, _Tally()
        else:
            if (
                checkpoint.get("schema") != CHECKPOINT_SCHEMA
                or checkpoint.get("run_id") != run_id
                or checkpoint.get("plugin_id") != self._plugin_id
                or checkpoint.get("contribution") != self._contribution
                or checkpoint.get("plan") != digest
                or checkpoint.get("options") != dict(options)
            ):
                raise PluginRunRefused(
                    "The run's tracks, options or plugin changed since it paused; start it again."
                )
            start = int(checkpoint.get("next_batch", 0))
            offset = int(checkpoint.get("outputs_bytes", 0))
            tally = _Tally.of(dict(checkpoint.get("tally", {})))
        with self._session_factory() as session:
            receipts = PluginRepository(session).batch_receipts(run_id, after=start - 1)
        finished: BatchReceipt | None = None
        for receipt in receipts:
            if receipt.receipt.get("plan") != digest:
                raise PluginRunRefused(
                    "The run's tracks, options or plugin changed since it paused; start it again."
                )
            if receipt.batch != start:
                break
            if receipt.batch == batches:
                finished = receipt
                break
            tally.add(receipt.batch, receipt.receipt)
            offset = receipt.outputs_end
            start += 1
        if checkpoint is None and finished is not None and not recover:
            raise PluginRunRefused("A run with this id already has outputs; start a new run.")
        if offset > (outputs.stat().st_size if outputs.exists() else 0):
            raise PluginRunRefused("The run's outputs are shorter than its checkpoint says.")
        return start, offset, tally, finished

    def _checkpoint(
        self,
        run_id: str,
        digest: str,
        options: Mapping[str, Any],
        next_batch: int,
        offset: int,
        tally: _Tally,
    ) -> dict[str, Any]:
        return {
            "schema": CHECKPOINT_SCHEMA,
            "run_id": run_id,
            "plugin_id": self._plugin_id,
            "contribution": self._contribution,
            "plan": digest,
            "options": dict(options),
            "next_batch": next_batch,
            "outputs_bytes": offset,
            "tally": tally.document(),
        }

    def _open(
        self, plugin: Any, broker: PluginBroker, install: Path, settings: UserSettings
    ) -> PluginSession:
        availability = self._runtime.availability()
        if not availability.available:
            raise PluginRuntimeUnavailable(availability.reason)
        started = runtime_plugin(plugin, install)
        prepare = getattr(self._runtime, "prepare", None)
        if callable(prepare):
            prepare(started)
        limits = plugin_limits(plugin, settings)
        try:
            return self._runtime.open(
                started,
                RuntimeLimits(
                    batch_seconds=limits.batch_seconds,
                    memory_mb=limits.memory_mb,
                    cpu_percent=settings.plugin_cpu_limit_percent,
                ),
                broker,
                Deadline(limits.batch_seconds),
            )
        except PluginBatchFailed as failure:
            raise PluginRunRefused(
                f"The plugin could not be started: {failure.reason}"
            ) from failure

    def _finish(
        self,
        plugin: InstalledPlugin,
        kind: str,
        session: PluginSession,
        broker: PluginBroker,
        install: Path,
        run_id: str,
        options: Mapping[str, Any],
        folder: Path,
        ledger: BatchLedger,
        tally: _Tally,
        writes_allowed: Callable[[], bool] | None,
    ) -> dict[str, Any] | None:
        """``finish`` (each page of a report) held, then kept as one step with the report's
        publication (see the module). Raises :class:`PluginWritesClosed` (nothing kept)."""

        title = ""
        columns: tuple[str, ...] = ()
        rows: list[tuple[Cell, ...]] = []
        summary: list[str] = []
        size = 0
        truncated = False
        refusals: list[Any] = []
        refused: list[str] = []
        last: FinishReport | None = None
        failure: PluginBatchFailed | None = None
        for page in range(1, MAX_REPORT_PAGES + 1):
            finished = finish_page(
                self._session_factory,
                plugin=plugin,
                contribution=self._contribution,
                session=session,
                broker=broker,
                settings=self._settings,
                run_id=run_id,
                folder=install,
                options=options,
                page=page,
                clock=self._clock,
                trust=self._trust,
                hold_store=True,
                writes_allowed=writes_allowed,
            )
            refusals += finished.refusals
            refused += finished.refused
            if (
                last is not None
                and finished.admitted is not None
                and (
                    finished.admitted.revision != last.admitted.revision  # type: ignore[union-attr]
                )
            ):
                failure = PluginBatchFailed("authority", CHANGED_DURING_BATCH)
                last = finished
                break
            last = finished
            if finished.failed:
                failure = PluginBatchFailed(
                    cast(FailureKind, finished.failed), finished.failure or ""
                )
                break
            if finished.page is None:
                break
            if page == 1:
                title, columns = finished.page.title, finished.page.columns
            elif finished.page.columns != columns:
                failure = PluginBatchFailed("protocol", "A report's pages share their columns.")
                break
            summary = list(finished.page.summary) or summary
            for row in finished.page.rows:
                size += sum(len(str(cell)) for cell in row) + len(row)
                if len(rows) >= MAX_REPORT_ROWS or size > MAX_REPORT_BYTES:
                    truncated = True
                    break
                rows.append(row)
            if truncated or not finished.page.more:
                break
        if last is None or last.admitted is None:
            broker.discard_store()
            raise PluginRunRefused(CHANGED_DURING_BATCH)
        admitted = last.admitted
        counts: dict[str, Any] = {"done": True}
        if failure is not None:
            broker.discard_store()
            journal_failure(
                self._session_factory,
                plugin=admitted,
                run_id=run_id,
                contribution=self._contribution,
                refusals=refusals,
                failure=failure,
                at=self._clock(),
                writes_allowed=writes_allowed,
                ledger=ledger,
                counts={**counts, "failed": failure.kind, "reason": failure.reason},
            )
            return {"failed": failure.kind, "failure": failure.reason}
        document: dict[str, Any] | None = None
        staged: tuple[Path, Path] | None = None
        if kind == "report":
            document = {
                "title": title,
                "columns": list(columns),
                "rows": len(rows),
                "summary": summary,
                "truncated": truncated,
                "csv": None,
                "json": None,
            }
            # Staged with the grants of the finish's admission; kept only if the record (so its
            # grants) is still that one inside the finish's commit.
            if grants_from_document(admitted.grants).effective().write_reports:
                staged = self._stage_report(folder, title, columns, rows, summary)
        files = None if staged is None else [path.name for path in self._report_paths(folder)]

        def publish(current: InstalledPlugin) -> Mapping[str, Any] | None:
            if files is None:
                return None
            if not grants_from_document(current.grants).effective().write_reports:
                return None
            return {
                "rows": len(rows),
                "columns": len(columns),
                "files": files,
                "truncated": truncated,
            }

        receipt_counts = {**counts, "report": document}
        try:
            published = commit_finish(
                self._session_factory,
                last=last,
                broker=broker,
                run_id=run_id,
                contribution=self._contribution,
                refusals=refusals,
                refused=refused,
                ledger=ledger,
                counts=receipt_counts,
                publish=publish,
                at=self._clock(),
                writes_allowed=writes_allowed,
            )
        except PluginWritesClosed:
            self._unstage(staged)
            raise
        except PluginBatchFailed as failed:
            self._unstage(staged)
            journal_failure(
                self._session_factory,
                plugin=admitted,
                run_id=run_id,
                contribution=self._contribution,
                refusals=(),
                failure=failed,
                at=self._clock(),
                writes_allowed=writes_allowed,
                ledger=ledger,
                counts={**counts, "failed": failed.kind, "reason": failed.reason},
            )
            return {"failed": failed.kind, "failure": failed.reason}
        if document is None:
            return None
        if published is not None and staged is not None:
            csv_path, json_path = self._publish(staged)
            document.update({"csv": str(csv_path), "json": str(json_path)})
        else:
            self._unstage(staged)
            document["preview_rows"] = [list(row) for row in rows[:100]]
        return document

    def _report_paths(self, folder: Path) -> tuple[Path, Path]:
        return folder / f"{self._contribution}.csv", folder / f"{self._contribution}.json"

    @staticmethod
    def _staging(path: Path) -> Path:
        return path.with_suffix(path.suffix + ".writing")

    def _stage_report(
        self,
        folder: Path,
        title: str,
        columns: Sequence[str],
        rows: Sequence[Sequence[Cell]],
        summary: Sequence[str],
    ) -> tuple[Path, Path]:
        """The host writes the report, staged beside its final names: a CSV (a header or a
        cell a spreadsheet would run as a formula is written as text, and the finished CSV is
        read back and checked first) and a JSON file (the literal values). They take their
        final names only after the finish's commit (:meth:`_publish`)."""

        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow([_csv_cell(name) for name in columns])
        for row in rows:
            writer.writerow([_csv_cell(cell) for cell in row])
        verify_csv(buffer.getvalue(), len(columns), len(rows))
        csv_path, json_path = self._report_paths(folder)
        for path, data in (
            (csv_path, buffer.getvalue().encode("utf-8")),
            (
                json_path,
                json.dumps(
                    {
                        "title": title,
                        "columns": list(columns),
                        "rows": [list(row) for row in rows],
                        "summary": list(summary),
                    },
                    ensure_ascii=False,
                    indent=1,
                ).encode("utf-8"),
            ),
        ):
            staging = self._staging(path)
            with staging.open("wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
        return self._staging(csv_path), self._staging(json_path)

    def _publish(self, staged: tuple[Path, Path]) -> tuple[Path, Path]:
        finals = tuple(path.with_suffix("") for path in staged)
        for source, final in zip(staged, finals, strict=True):
            if source.exists():
                os.replace(source, final)
        return finals[0], finals[1]

    @staticmethod
    def _unstage(staged: tuple[Path, Path] | None) -> None:
        for path in staged or ():
            path.unlink(missing_ok=True)

    def _finished(
        self,
        run_id: str,
        plan: Sequence[PlannedBatch],
        tally: _Tally,
        total_tracks: int,
        folder: Path,
        receipt: BatchReceipt,
    ) -> dict[str, Any]:
        """A run whose finish was kept: its counts from the finish receipt, and its published
        report's staged files put in place (the process may have stopped before)."""

        saved = dict(receipt.receipt)
        result = self._result("completed", run_id, plan, tally, total_tracks, None)
        document = saved.get("report")
        if saved.get("failed"):
            result["report"] = {"failed": saved["failed"], "failure": saved.get("reason")}
            return result
        if isinstance(document, Mapping):
            shown = dict(document)
            if saved.get("published"):
                csv_path, json_path = self._report_paths(folder)
                self._publish((self._staging(csv_path), self._staging(json_path)))
                shown.update({"csv": str(csv_path), "json": str(json_path)})
            result["report"] = shown
        return result

    def _result(
        self,
        status: str,
        run_id: str,
        plan: Sequence[PlannedBatch],
        tally: _Tally,
        total_tracks: int,
        checkpoint: dict[str, Any] | None,
    ) -> dict[str, Any]:
        return {
            "status": status,
            "run_id": run_id,
            "plugin_id": self._plugin_id,
            "contribution": self._contribution,
            "batches": {"done": tally.batches, "total": len(plan)},
            "tracks": {"done": tally.tracks, "total": total_tracks},
            "proposals_recorded": tally.proposals,
            "findings": tally.findings,
            "evidence": tally.evidence,
            "refused_outputs": tally.refused_outputs,
            "skipped_tracks": tally.skipped,
            "failed_batches": list(tally.failed),
            "outputs": str(self._output_folder / run_id / OUTPUTS_NAME),
            "checkpoint": checkpoint,
            "report": None,
            "media_changed": False,
        }


def read_outputs(path: Path) -> list[dict[str, Any]]:
    """A run's findings and evidence, as the host wrote them."""

    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


_KIND_PREFIX: Final = re.compile(rb'^\{"batch": \d+, "kind": "(finding|evidence)"')


def read_outputs_page(
    path: Path, *, end: int, kind: str | None = None, offset: int = 0, limit: int = 50
) -> tuple[list[dict[str, Any]], int]:
    """A page of a run's findings and evidence, read line by line from the committed prefix
    (``end`` bytes: what its receipts hold), never the whole file (T0994). Only the page's
    lines are decoded; ``kind`` is read from each line's start, as the host writes it. A final
    line without its newline (a write in progress) is left out. Returns the page and how many
    lines of ``kind`` the prefix holds."""

    items: list[dict[str, Any]] = []
    total = 0
    if end <= 0 or not path.is_file():
        return items, total
    wanted = None if kind is None else kind.encode("ascii")
    read = 0
    with path.open("rb") as handle:
        for line in handle:
            read += len(line)
            if read > end or not line.endswith(b"\n"):
                break
            match = _KIND_PREFIX.match(line)
            if match is None or (wanted is not None and match.group(1) != wanted):
                continue
            if offset <= total < offset + limit:
                with contextlib.suppress(ValueError):
                    items.append(json.loads(line))
            total += 1
    return items, total


__all__ = [
    "OUTPUTS_NAME",
    "PLAN_NAME",
    "WRITER_UNAVAILABLE",
    "PlannedBatch",
    "PluginRun",
    "PluginRunRefused",
    "plan_batches",
    "plan_digest",
    "read_outputs",
    "read_outputs_page",
    "read_plan",
    "skipped_note",
    "write_plan",
]
