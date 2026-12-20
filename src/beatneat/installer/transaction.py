"""Transactions: ordered steps, a durable journal, and undo in reverse order on any failure.

Every operation (install, update, repair, rollback, uninstall) is a list of :class:`Step` s.
Before a step runs, the journal (``<root>/journal/active.json``) records it as ``applying``
with its parameters and its undo record; each step writes into its record what it is about to
change *before* it changes it (:meth:`Context.checkpoint`). When a step fails, or the user
presses Ctrl+C, the steps that ran (the failing one included: its undo tolerates a partial
apply) are undone newest first, and the journal ends ``rolled_back``. When the installer itself
dies mid-operation, the next run finds the journal still ``running`` and rolls it back from the
records alone (:func:`resume_rollback`): no step needs anything that only lived in memory, and no
secret is ever in a record.

Commit actions run only after every step succeeded and the journal says ``committed``: removing
held folders after an uninstall, pruning the version before the previous one. They cannot be
undone, and a failure there is reported, never rolled back.
"""

from __future__ import annotations

import contextlib
import json
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Final

from beatneat.installer.environment import InstallerEnvironment
from beatneat.installer.layout import InstallLayout, Manifest, atomic_write_text
from beatneat.installer.logs import OperationLog, Secrets, utc_iso, utc_stamp
from beatneat.installer.progress import InstallControl
from beatneat.installer.system import SystemActions

JOURNAL_NAME: Final = "active.json"
_REGISTRY: dict[str, type[Step]] = {}


class StepFailed(RuntimeError):
    """A step that could not complete; ``hint`` says what the user can do."""

    def __init__(self, message: str, *, hint: str = "") -> None:
        super().__init__(message)
        self.hint = hint


ProgressCallback = Callable[[str, str, float], None]


@dataclass(slots=True)
class Context:
    """What every step can use. ``secrets`` lives in memory only."""

    env: InstallerEnvironment
    layout: InstallLayout
    system: SystemActions
    log: OperationLog
    manifest: Manifest
    secrets: Secrets = field(default_factory=Secrets)
    progress: ProgressCallback | None = None
    journal: Journal | None = None
    # Results a later step or the report reads (never persisted beyond the journal).
    notes: dict[str, Any] = field(default_factory=dict)
    control: InstallControl | None = None
    # 0.8.59: the running step's share of the whole operation (start, width), so a step's own
    # fraction (0 to 1 of the step) moves the operation's bar instead of resetting it.
    span: tuple[float, float] | None = None

    def checkpoint(self) -> None:
        """Persist the running step's record now (before a change it describes)."""

        if self.journal is not None:
            self.journal.save()

    def report(self, step: str, message: str, fraction: float = 0.0) -> None:
        """A step's progress: ``fraction`` of the running step (0 to 1), shown as its share of
        the whole operation (0.8.59: until then it was shown as the whole operation's)."""

        if self.control is not None and message not in {"running", "done", "failed", "undoing"}:
            self.control.partial(fraction, self.log.redact(message))
        if self.span is not None:
            start, width = self.span
            fraction = start + width * max(0.0, min(1.0, fraction))
        self.report_overall(step, message, fraction)

    def report_overall(self, step: str, message: str, fraction: float) -> None:
        """The whole operation's progress (``fraction`` of every step)."""

        message = self.log.redact(message)
        if self.progress is not None:
            self.progress(step, message, fraction)


class Step:
    """One reversible action. Subclasses set ``kind`` and implement apply and undo."""

    kind: ClassVar[str] = ""
    weight: ClassVar[int] = 1

    def __init__(self, title: str, params: dict[str, Any] | None = None) -> None:
        self.title = title
        self.params: dict[str, Any] = dict(params or {})

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if cls.kind:
            _REGISTRY[cls.kind] = cls

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        raise NotImplementedError

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        """Reverse :meth:`apply`; must tolerate a partial apply and run twice harmlessly."""

    def describe(self) -> str:
        return self.title

    def to_json(self) -> dict[str, Any]:
        return {"kind": self.kind, "title": self.title, "params": self.params}


def step_from_json(data: dict[str, Any]) -> Step:
    kind = str(data.get("kind", ""))
    cls = _REGISTRY.get(kind)
    if cls is None:
        raise ValueError(f"unknown step kind in the journal: {kind}")
    step = cls.__new__(cls)
    Step.__init__(step, str(data.get("title", kind)), dict(data.get("params", {})))
    return step


@dataclass(slots=True)
class JournalEntry:
    step: Step
    status: str = "pending"  # pending, applying, applied, failed, undone, undo_failed
    record: dict[str, Any] = field(default_factory=dict)
    error: str = ""


class Journal:
    """The running operation's journal on disk."""

    def __init__(self, path: Path, operation: str, entries: list[JournalEntry]) -> None:
        self.path = path
        self.operation = operation
        self.entries = entries
        self.state = "running"
        self.started = utc_iso()
        self.id = utc_stamp()
        self.log_path = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "operation": self.operation,
            "id": self.id,
            "state": self.state,
            "started": self.started,
            "log": self.log_path,
            "steps": [
                {
                    **entry.step.to_json(),
                    "status": entry.status,
                    "record": entry.record,
                    "error": entry.error,
                }
                for entry in self.entries
            ],
        }

    def save(self) -> None:
        """Write the journal; skipped while its folder does not exist (before the install root
        is created, and after a rolled-back install removed it)."""

        if self.path.parent.is_dir():
            atomic_write_text(self.path, json.dumps(self.to_json(), indent=2, default=str))

    def finish(self, state: str) -> None:
        self.state = state
        if not self.path.parent.is_dir():
            return
        self.save()
        archive = self.path.with_name(f"{self.operation}-{self.id}-{state}.json")
        with contextlib.suppress(OSError):
            self.path.replace(archive)

    @classmethod
    def load(cls, path: Path) -> Journal:
        data = json.loads(path.read_text(encoding="utf-8"))
        entries = [
            JournalEntry(
                step=step_from_json(item),
                status=str(item.get("status", "pending")),
                record=dict(item.get("record", {})),
                error=str(item.get("error", "")),
            )
            for item in data.get("steps", [])
        ]
        journal = cls(path, str(data.get("operation", "operation")), entries)
        journal.state = str(data.get("state", "running"))
        journal.started = str(data.get("started", ""))
        journal.id = str(data.get("id", utc_stamp()))
        journal.log_path = str(data.get("log", ""))
        return journal


@dataclass(slots=True)
class TransactionResult:
    operation: str
    committed: bool
    failed_step: str | None = None
    error: str | None = None
    hint: str = ""
    undone: list[str] = field(default_factory=list)
    undo_failures: list[str] = field(default_factory=list)
    applied: list[str] = field(default_factory=list)
    commit_warnings: list[str] = field(default_factory=list)

    @property
    def rolled_back(self) -> bool:
        return not self.committed and not self.undo_failures


CommitAction = Callable[[Context], None]


class Transaction:
    """Run ``steps`` under a journal; undo the ones that ran when any fails."""

    def __init__(
        self,
        ctx: Context,
        operation: str,
        steps: list[Step],
        *,
        journal_dir: Path,
        commit_actions: list[tuple[str, CommitAction]] | None = None,
    ) -> None:
        self.ctx = ctx
        self.operation = operation
        self.steps = steps
        self.journal = Journal(
            journal_dir / JOURNAL_NAME, operation, [JournalEntry(step) for step in steps]
        )
        self.commit_actions = commit_actions or []

    def run(self) -> TransactionResult:
        ctx = self.ctx
        control = ctx.control
        if control is not None:
            control.prepare([(step.title, step.weight) for step in self.steps])
        ctx.journal = self.journal
        self.journal.log_path = str(ctx.log.path or "")
        result = TransactionResult(self.operation, committed=False)
        total = sum(max(1, entry.step.weight) for entry in self.journal.entries) or 1
        done = 0
        ctx.log.step(f"{self.operation}: {len(self.steps)} steps")
        for index, entry in enumerate(self.journal.entries):
            step = entry.step
            if control is not None and not control.begin(index):
                return self._put_back(result, f"Before {step.title}")
            entry.status = "applying"
            self._save_quietly()
            ctx.report_overall(step.title, "running", done / total)
            ctx.log.step(f"{step.kind}: {step.title}")
            ctx.span = (done / total, max(1, step.weight) / total)
            try:
                ctx.env.fault(f"step:{step.kind}")
                step.apply(ctx, entry.record)
                ctx.env.fault(f"step-after:{step.kind}")
            except BaseException as exc:  # Ctrl+C rolls back too
                ctx.span = None
                entry.status = "failed"
                entry.error = ctx.log.redact(_error_text(exc))
                ctx.log.error(f"{step.kind} failed: {entry.error}")
                if not isinstance(exc, (StepFailed, KeyboardInterrupt)):
                    ctx.log.output("traceback", "".join(traceback.format_exception(exc)))
                self._save_quietly()
                ctx.report_overall(step.title, "failed", done / total)
                result.failed_step = step.title
                result.error = entry.error
                result.hint = ctx.log.redact(exc.hint) if isinstance(exc, StepFailed) else ""
                self._rollback(result)
                return result
            ctx.span = None
            entry.status = "applied"
            result.applied.append(step.title)
            self._save_quietly()
            done += max(1, step.weight)
            if control is not None:
                control.complete_step()
            ctx.report_overall(step.title, "done", done / total)
        if control is not None and not control.begin_commit():
            return self._put_back(result, "Before finishing")
        self.journal.finish("committed")
        result.committed = True
        ctx.log.step(f"{self.operation}: committed")
        for title, action in self.commit_actions:
            try:
                action(ctx)
                ctx.log.info(f"after commit: {title}")
            except Exception as exc:
                message = ctx.log.redact(f"{title}: {_error_text(exc)}")
                result.commit_warnings.append(message)
                ctx.log.warn(f"after commit: {message}")
        if control is not None:
            control.finish("finished")
        return result

    def _save_quietly(self) -> None:
        try:
            self.journal.save()
        except OSError as exc:
            self.ctx.log.warn(f"the journal could not be saved: {exc}")

    def _put_back(self, result: TransactionResult, reached: str) -> TransactionResult:
        result.failed_step = reached
        result.error = "Setup was stopped by request."
        self._rollback(result)
        return result

    def _rollback(self, result: TransactionResult) -> None:
        rollback(self.ctx, self.journal, result)


def rollback(ctx: Context, journal: Journal, result: TransactionResult) -> None:
    """Undo every step that ran or started, newest first, and close the journal."""

    ctx.log.step(f"{journal.operation}: rolling back")
    if ctx.control is not None:
        ctx.control.rolling_back("Putting setup changes back")
    ctx.span = None
    for entry in reversed(journal.entries):
        if entry.status not in {"applying", "applied", "failed", "undo_failed"}:
            continue
        step = entry.step
        if ctx.control is not None:
            ctx.control.rolling_back(step.title)
        ctx.report(step.title, "undoing", 0.0)
        try:
            ctx.env.fault(f"undo:{step.kind}")
            step.undo(ctx, entry.record)
        except Exception as exc:
            entry.status = "undo_failed"
            message = ctx.log.redact(f"{step.title}: {_error_text(exc)}")
            result.undo_failures.append(message)
            ctx.log.error(f"undo of {step.kind} failed: {_error_text(exc)}")
        else:
            entry.status = "undone"
            result.undone.append(step.title)
            ctx.log.step(f"undone: {step.kind}")
        with contextlib.suppress(OSError):
            journal.save()
    state = "rolled_back" if not result.undo_failures else "rollback_incomplete"
    with contextlib.suppress(OSError):
        journal.finish(state)
    ctx.log.step(f"{journal.operation}: {state}")
    if ctx.control is not None:
        ctx.control.finish("rolled-back" if not result.undo_failures else "rollback-incomplete")


def pending_journal(folder: Path) -> Journal | None:
    """The journal in ``folder`` of an operation that never finished (the installer died)."""

    path = folder / JOURNAL_NAME
    if not path.is_file():
        return None
    try:
        journal = Journal.load(path)
    except (OSError, ValueError, KeyError) as exc:
        raise RuntimeError(f"the unfinished operation's journal cannot be read: {exc}") from exc
    return journal if journal.state in {"running", "rollback_incomplete"} else None


def resume_rollback(ctx: Context, journal: Journal) -> TransactionResult:
    """Roll back an operation an earlier run left unfinished, from its journal alone."""

    result = TransactionResult(journal.operation, committed=False, failed_step="(interrupted)")
    ctx.journal = journal
    rollback(ctx, journal, result)
    return result


def _error_text(exc: BaseException) -> str:
    if isinstance(exc, KeyboardInterrupt):
        return "cancelled (Ctrl+C)"
    text = str(exc).strip()
    return (
        f"{type(exc).__name__}: {text}"
        if text and not isinstance(exc, StepFailed)
        else (text or type(exc).__name__)
    )


__all__ = [
    "JOURNAL_NAME",
    "CommitAction",
    "Context",
    "Journal",
    "JournalEntry",
    "Step",
    "StepFailed",
    "Transaction",
    "TransactionResult",
    "pending_journal",
    "resume_rollback",
    "rollback",
    "step_from_json",
]
