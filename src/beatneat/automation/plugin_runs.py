"""Plugin dispatch: ``library.plugins.run`` and ``library.plugins.results`` (plugins that propose,
phase 5, part 2).

* :meth:`PluginRunOperations.run` (``library.plugins.run``) runs one contribution of one enabled
  plugin over a scope (selected tracks, a folder, an album or the Library) as an **operation
  run** on the shared job controls (``automation/runs.py``): Start, **Pause** (it holds before
  the next batch, keeps its place and survives a restart), **Continue** (it goes on with the
  next batch, never repeating or skipping one) and **Cancel** (it ends at the next batch and its
  place is discarded; what it already sent stays, and nothing it sent is a file change). Its
  progress is the run's: "X of Y tracks done · N% · time left", with ``done``, ``total``,
  ``percent`` and ``eta_seconds`` in the run's document. ``operations.runs.stop`` is the
  deprecated alias of Pause, as for every run.
* The first segment plans the batches once (``application/plugin_runs.plan_batches``) and
  freezes the plan in the run's folder (``<plugin folder>/runs/<plugin run>/plan.json``);
  Continue, after a Pause, a restart or an interruption, reads that plan and the run's saved
  position (its ``checkpoint``), so a track added or removed meanwhile changes nothing.
* Each batch is admitted afresh and kept as the host keeps it (``application/plugin_host``):
  a check's findings and a source's evidence in the run's ``outputs.jsonl``; a source's
  evidence also as each track's newest (``plugin_evidence``, which Deep Research reads); the
  proposals as Review candidates of ``plugin:<id>``, badged, never approved automatically.
  A process that may no longer write the database (a closing window, the writer moved) keeps
  nothing of the batch and pauses the run by itself (``stop_reason`` ``writer_unavailable``).
  T0998: "may write" is the segment's writer permit (``automation/writer_permit``): the writer
  acquisition it was admitted under, read again inside each commit's own transaction, so a
  takeover by another process stops the run's commits before this process's heartbeat notices.
* :meth:`PluginRunOperations.results` (``library.plugins.results``, read-only): a run's status,
  progress, controls and counts, its report (where the host wrote it), and a page of what it
  found (findings and evidence, with each track's path), read line by line from the outputs its
  batch receipts hold (T0994), never the whole file.
* Every batch is one durable step (T0994): its outputs are written before its commit, and its
  receipt is written in the commit's transaction; Continue (also the new run of a run
  interrupted before its first saved place reached the database) reads the receipts before it
  starts the plugin, so a committed batch is never sent again (``application/plugin_runs``).

Nothing here writes a library file, a tag or a setting.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import Select, select

from beatneat.application.library_boundaries import available_mutation_roots
from beatneat.application.plugin_runs import (
    OUTPUTS_NAME,
    PLAN_NAME,
    PluginRun,
    PluginRunRefused,
    plan_batches,
    read_outputs_page,
    read_plan,
    write_plan,
)
from beatneat.application.plugin_runtime import PluginRuntimeUnavailable
from beatneat.application.plugin_trust import TrustAuthority
from beatneat.automation.plugin_operations import plugin_service
from beatneat.automation.tempo_key_batch import TempoKeyScope, _scope_query
from beatneat.automation.writer_permit import WriterPermit
from beatneat.db.inventory_scope import library_files
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plugin_repository import PluginRepository
from beatneat.db.repositories import RootRepository
from beatneat.domain.plugin_manifest import (
    BatchKind,
    PluginManifestError,
    manifest_from_document,
)
from beatneat.domain.plugin_provider import valid_plugin_id

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.db.plugin_repository import InstalledPlugin

PLUGIN_RUN: Final = "library.plugins.run"
PLUGIN_RESULTS: Final = "library.plugins.results"
# Where dispatched runs keep their plan and outputs, inside the plugin folder.
RUNS_FOLDER: Final = "runs"
MAX_PAGE: Final = 256
# The argument that names a dispatched run's own folder (fixed at submit, kept by Continue).
RUN_FOLDER_ARGUMENT: Final = "_plugin_run_id"
WRITER_REQUIRED: Final = "Running a plugin needs the Library writer to be available."
EMPTY_SCOPE: Final = "The chosen scope holds no Library tracks to run the plugin on."
_KINDS: Final = frozenset({"finding", "evidence"})


class PluginRunScope(TempoKeyScope):
    """Selected tracks, a folder tree, an album, or the Library."""


class PluginRunRequest(BaseModel):
    """The arguments of ``library.plugins.run``."""

    model_config = ConfigDict(extra="forbid")
    plugin_id: str = Field(min_length=1, max_length=48)
    contribution: str = Field(min_length=1, max_length=48)
    scope: PluginRunScope
    options: dict[str, Any] = Field(default_factory=dict)


def _request(arguments: Mapping[str, Any]) -> PluginRunRequest:
    values = {key: value for key, value in arguments.items() if not key.startswith("_")}
    try:
        request = PluginRunRequest.model_validate(values)
    except ValidationError as exc:
        errors = exc.errors()
        where = ".".join(str(part) for part in errors[0]["loc"]) if errors else ""
        message = errors[0]["msg"] if errors else "invalid"
        raise ValueError(f"Check {where or 'the arguments'}: {message}.") from exc
    if not valid_plugin_id(request.plugin_id):
        raise ValueError("Name a plugin by its id, such as example-tag-tidy.")
    return request


def _run_folder_id(value: object) -> str | None:
    if isinstance(value, str) and 1 <= len(value) <= 64 and value.isascii() and value.isalnum():
        return value
    return None


class PluginRunOperations:
    """``library.plugins.run`` and ``library.plugins.results`` over one service."""

    def __init__(self, service: AutomationService) -> None:
        self.service = service
        self.sessions = service.session_factory
        self._plugins = plugin_service(service)
        self._trust = service.plugin_trust or TrustAuthority()

    # -- where runs live ---------------------------------------------------------------------

    def runs_folder(self) -> Path:
        return self._plugins.plugin_folder() / RUNS_FOLDER

    # -- submit --------------------------------------------------------------------------------

    def arguments_for_submit(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        """Check a run before it is stored: the plugin is installed and enabled, plugins may
        run here, the contribution exists and this process may write. The run's folder id is
        fixed now, so every segment and Continue use the same folder."""

        if not self.service.derived_writes_allowed():
            raise ValueError(WRITER_REQUIRED)
        request = _request(arguments)
        self._contribution(request)
        self._query(request.scope)
        return {
            "plugin_id": request.plugin_id,
            "contribution": request.contribution,
            "scope": request.scope.model_dump(mode="json", exclude_defaults=True),
            "options": dict(request.options),
            RUN_FOLDER_ARGUMENT: uuid.uuid4().hex,
        }

    def _contribution(self, request: PluginRunRequest) -> tuple[InstalledPlugin, BatchKind]:
        settings = self.service._settings()
        if settings.plugins_allowed == "off":
            raise ValueError("Plugins allowed is off in Settings > Plugins, so no plugin runs.")
        with self.sessions() as session:
            plugin = PluginRepository(session).get(request.plugin_id)
        if plugin is None or plugin.state == "removed":
            raise ValueError("No plugin with this id is installed.")
        if plugin.state != "enabled":
            raise ValueError("This plugin is not enabled. Enable it in Settings > Plugins first.")
        try:
            manifest = manifest_from_document(plugin.manifest)
        except PluginManifestError as exc:
            raise ValueError("The installed plugin's record is unreadable.") from exc
        found = next(
            (item for item in manifest.contributions if item.key == request.contribution), None
        )
        if found is None:
            raise ValueError("This plugin has no such contribution.")
        return plugin, found.batch

    def _roots(self) -> tuple[Path, ...]:
        settings = self.service._settings()
        with self.sessions() as session:
            return available_mutation_roots(RootRepository(session).list_roots(), settings)

    def _query(self, scope: PluginRunScope, *, check_selection: bool = True) -> Select[int]:
        with self.sessions() as session:
            library = library_files(session)
        return _scope_query(scope, self._roots(), library, check_selection=check_selection)

    def _scope_paths(self, scope: PluginRunScope) -> list[Path]:
        query = self._query(scope, check_selection=False)
        with self.sessions() as session:
            rows = session.execute(
                select(InventoryRecordModel.path)
                .where(InventoryRecordModel.id.in_(query))
                .order_by(InventoryRecordModel.normalized_path)
            ).all()
        return [Path(str(path)) for (path,) in rows]

    # -- the run -------------------------------------------------------------------------------

    def run(
        self,
        arguments: Mapping[str, Any],
        *,
        operation_run_id: str,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        checkpoint: Mapping[str, Any] | None = None,
        save_checkpoint: Callable[[dict[str, Any]], None] | None = None,
        restart_count: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        """One segment of ``library.plugins.run`` (see the module)."""

        # T0998: the writer acquisition this segment may write under, checked again before each
        # batch and journal and inside each commit (automation/writer_permit.py).
        permit = WriterPermit.admit(self.service)
        if permit is None:
            raise ValueError(WRITER_REQUIRED)
        request = _request(arguments)
        plugin, batch_kind = self._contribution(request)
        folder_id = _run_folder_id(arguments.get(RUN_FOLDER_ARGUMENT)) or operation_run_id
        saved = checkpoint if checkpoint and checkpoint.get("run_id") == folder_id else None
        if checkpoint is not None and saved is None and restart_count is not None:
            restart_count()
        runs = self.runs_folder()
        folder = runs / folder_id
        if saved is None and not (folder / PLAN_NAME).is_file():
            paths = self._scope_paths(request.scope)
            plan = plan_batches(self.sessions, paths, batch_kind)
            if not plan:
                raise ValueError(EMPTY_SCOPE)
            write_plan(folder, plan)
        else:
            # Continue, or (T0994) the new run of one interrupted before its first saved place
            # was stored: the frozen plan, and the receipts say what already finished.
            try:
                plan = read_plan(folder)
            except PluginRunRefused as exc:
                raise ValueError(str(exc)) from exc

        def tracks_done(done: int, total: int, note: str = "") -> None:
            if progress is not None:
                progress(done, total, note)

        runner = PluginRun(
            self.sessions,
            plugin_id=plugin.id,
            contribution=request.contribution,
            runtime=self._plugins.runtime,
            settings=self.service._settings,
            output_folder=runs,
            trust=self._trust,
            progress=tracks_done,
        )
        try:
            result = runner.run(
                (),
                run_id=folder_id,
                options=request.options,
                checkpoint=saved,
                should_pause=is_cancelled,
                save_checkpoint=save_checkpoint,
                plan=plan,
                writes_allowed=permit,
                recover=True,
            )
        except (PluginRunRefused, PluginRuntimeUnavailable, PluginManifestError) as exc:
            raise ValueError(str(exc)) from exc
        result.pop("checkpoint", None)
        result.update(
            plugin_run_id=folder_id,
            plugin_name=plugin.name,
            plugin_version=plugin.version,
            unit="tracks",
        )
        return result

    # -- results ---------------------------------------------------------------------------

    def results(
        self,
        run_id: str,
        *,
        kind: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> dict[str, Any]:
        """``library.plugins.results`` (read-only; see the module)."""

        if kind is not None and kind not in _KINDS:
            raise ValueError("kind is finding or evidence.")
        if isinstance(offset, bool) or int(offset) < 0:
            raise ValueError("offset is 0 or more.")
        if isinstance(limit, bool) or not 1 <= int(limit) <= MAX_PAGE:
            raise ValueError(f"limit is 1-{MAX_PAGE}.")
        run = self.service.get_operation_run(run_id, items_limit=1)
        if run.get("operation") != PLUGIN_RUN:
            raise ValueError("No plugin run has this run ID.")
        stored_arguments = run.get("arguments")
        arguments: Mapping[str, Any] = (
            stored_arguments if isinstance(stored_arguments, Mapping) else {}
        )
        stored_result = run.get("result")
        result: Mapping[str, Any] = stored_result if isinstance(stored_result, Mapping) else {}
        folder_id = (
            _run_folder_id(result.get("plugin_run_id"))
            or _run_folder_id(arguments.get(RUN_FOLDER_ARGUMENT))
            or _run_folder_id(run_id)
            or run_id
        )
        folder = self.runs_folder() / folder_id
        with self.sessions() as session:
            repository = PluginRepository(session)
            proposals = repository.proposals_in_run(folder_id)
            evidence_kept = repository.evidence_in_run(folder_id)
            receipts = repository.batch_receipts(folder_id)
            committed = repository.committed_outputs_end(folder_id)
        # T0994: only the committed prefix (what the receipts hold), a page at a time.
        page, total = read_outputs_page(
            folder / OUTPUTS_NAME, end=committed, kind=kind, offset=int(offset), limit=int(limit)
        )
        counts = {
            "findings": sum(int(item.receipt.get("findings", 0)) for item in receipts),
            "evidence": sum(int(item.receipt.get("evidence", 0)) for item in receipts),
            "skipped_tracks": sum(int(item.receipt.get("skipped", 0)) for item in receipts),
            "proposals_in_review": proposals,
            "evidence_for_deep_research": evidence_kept,
        }
        return {
            "read_only": True,
            "run_id": run_id,
            "plugin_run_id": folder_id,
            "plugin_id": arguments.get("plugin_id"),
            "contribution": arguments.get("contribution"),
            "status": run.get("status"),
            "stop_reason": run.get("stop_reason"),
            "progress": run.get("progress"),
            "controls": run.get("controls"),
            "counts": counts,
            "report": result.get("report"),
            "failed_batches": list(result.get("failed_batches") or []),
            "planned": (folder / PLAN_NAME).is_file(),
            "items": page,
            "total": total,
            "offset": int(offset),
            "limit": int(limit),
            "media_changed": False,
        }


__all__ = [
    "EMPTY_SCOPE",
    "MAX_PAGE",
    "PLUGIN_RESULTS",
    "PLUGIN_RUN",
    "RUNS_FOLDER",
    "RUN_FOLDER_ARGUMENT",
    "WRITER_REQUIRED",
    "PluginRunOperations",
    "PluginRunRequest",
    "PluginRunScope",
]
