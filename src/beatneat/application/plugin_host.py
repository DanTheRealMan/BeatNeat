"""Run one batch of a plugin's contribution through the runtime (plugins that propose).

This is the host's side of the runtime seam (``application/plugin_runtime``). Each batch is
**admitted** afresh (:func:`admit_batch`): the settings are read again, and so are the plugin's
record (its revision, package, grants and state), its entry on the reviewed list (still listed,
same package and component, not revoked) and, for a plugin in development, the developer-mode
switch. The views, the broker's hosts (``application/plugin_broker``), the session's grants and
the limits all come from that admission, never from an earlier batch. The batch then runs
within one :class:`~beatneat.application.plugin_runtime.Deadline` (Time per batch).

**Safe points.** The whole admission (:class:`BatchAuthority`: Plugins allowed, Developer mode
for a plugin in development, the reviewed list's entry and the record's revision) is checked
again at each safe point: before the broker dispatches a request (after its pacing), when the
plugin's answer is in, and inside the write transaction that keeps what the batch sent. A change
of a grant, of a switch in Settings or of the reviewed list takes effect at the next safe point;
a batch whose authority no longer holds there keeps nothing (``authority``). The deadline is
checked at the same transaction: what the batch sent is kept only while the batch is on time
(``timeout``). Its store writes are applied as one change whose final state must fit the store
(``store`` when another batch filled it meanwhile).

A batch that times out, runs out of memory, traps or breaks the protocol fails: its tracks are
reported failed (never "no problems found"), nothing it sent is stored (its store writes
included), and the journal records it (``batch_failed``) with every refused request
(``request_refused``). A successful batch's proposals, and its store writes, are recorded in one
transaction that checks the plugin's revision again; its findings (a check's) and evidence (a
source's) are read strictly (``domain/plugin_outputs``) and handed back, and what is refused is
counted and journaled (``output_refused``). After a run's last batch, :func:`finish_page` asks
the plugin to finish, once for each page of a report. The run itself is
``application/plugin_runs``; the operation runs of a later phase call it with Start, Pause,
Continue and Cancel.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application.plugin_broker import PluginBroker, Refusal
from beatneat.application.plugin_proposals import (
    CHANGED_DURING_BATCH,
    PluginProposalSink,
    ProposalReport,
    TrackSnapshot,
    plugin_limits,
)
from beatneat.application.plugin_runtime import (
    STORE_CHANGED,
    BatchOutput,
    Deadline,
    PluginBatchFailed,
    PluginRuntime,
    PluginRuntimeUnavailable,
    PluginSession,
    RuntimeLimits,
    RuntimePlugin,
    TrackView,
    track_view,
)
from beatneat.application.plugin_trust import PluginTrustError, TrustAuthority
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plugin_repository import InstalledPlugin, PluginRepository, PluginStoreFull
from beatneat.db.repositories import normalize_path
from beatneat.domain.plugin_manifest import (
    PluginManifest,
    PluginManifestError,
    grants_from_document,
    manifest_from_document,
)
from beatneat.domain.plugin_outputs import (
    MAX_EVIDENCE_PER_TRACK,
    MAX_FINDINGS_PER_TRACK,
    PluginFinding,
    PluginSourceEvidence,
    ReportPage,
    evidence_from_document,
    finding_from_document,
    per_track_limited,
    report_page_from_document,
)
from beatneat.domain.plugin_proposals import PluginProposalRefused
from beatneat.plugin_host.engine import timeout_reason
from beatneat.providers.http import HttpTransport

MAX_BATCH_TRACKS: Final = 50
# At most this many refused requests are journaled one by one per batch; the rest are counted.
_JOURNALED_REFUSALS: Final = 20
PLUGINS_OFF: Final = "Plugins are off in Settings > Plugins."
NOT_ENABLED: Final = "This plugin is not enabled."
DEVELOPER_MODE_OFF: Final = "A plugin in development runs only with Developer mode on."

SettingsSource = UserSettings | Callable[[], UserSettings]


@dataclass(frozen=True, slots=True)
class BatchReport:
    """What one batch did: its tracks, its proposals, or why it failed."""

    tracks: int
    proposals: ProposalReport
    failed: str | None = None
    failure: str | None = None
    logs: tuple[str, ...] = ()
    refused_requests: int = 0
    findings: tuple[PluginFinding, ...] = field(default=())
    evidence: tuple[PluginSourceEvidence, ...] = field(default=())
    # Findings and evidence refused (each journaled with its reason).
    refused_outputs: int = 0
    # The batch's run references and the tracks they stand for.
    refs: Mapping[str, Path] = field(default_factory=dict)
    # The plugin's record revision the batch was admitted on.
    revision: int = 0
    # T0994: the batch's planned slots, and those not sent because their track is no longer the
    # planned record (removed, or another record took the path): counted done, shown skipped.
    slots: int = 0
    skipped: int = 0

    def document(self) -> dict[str, Any]:
        return {
            "tracks": self.tracks,
            "skipped": self.skipped,
            "failed": self.failed,
            "failure": self.failure,
            "refused_requests": self.refused_requests,
            "refused_outputs": self.refused_outputs,
            "findings": len(self.findings),
            "evidence": len(self.evidence),
            "proposals": self.proposals.document(),
        }


@dataclass(frozen=True, slots=True)
class FinishReport:
    """What one ``finish`` call gave: a report's page, or why it failed."""

    page: ReportPage | None = None
    failed: str | None = None
    failure: str | None = None
    refused_outputs: int = 0
    # T0994, a held finish (``hold_store``): the record and authority it was admitted on, and
    # what its caller journals and commits with the run's finish (nothing is kept before).
    admitted: InstalledPlugin | None = None
    authority: BatchAuthority | None = None
    refusals: tuple[Refusal, ...] = ()
    refused: tuple[str, ...] = ()


class BatchLedger:
    """Where a dispatched run keeps one batch (T0994): its findings and evidence in the run's
    ``outputs.jsonl``, written (and flushed to disk) before the batch's commit, and the batch's
    receipt, written in the commit's transaction with how far the outputs hold it. A batch whose
    commit did not land leaves no receipt, and its lines are cut away; one whose commit landed
    is never sent again (``application/plugin_runs`` reads the receipts before it starts)."""

    def __init__(self, *, run_id: str, index: int, outputs: Path, start: int, plan: str) -> None:
        self.run_id = run_id
        self.index = index
        self.outputs = outputs
        self.start = start
        self.end = start
        self.plan = plan

    def keep(self, lines: Sequence[Mapping[str, Any]]) -> None:
        self.drop()
        if not lines:
            return
        data = "".join(json.dumps(dict(line), ensure_ascii=False) + "\n" for line in lines)
        with self.outputs.open("ab") as handle:
            handle.write(data.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
            self.end = handle.tell()

    def drop(self) -> None:
        """Cut the lines this batch wrote (its commit did not land, or it failed)."""

        if self.outputs.exists() and self.outputs.stat().st_size != self.start:
            with self.outputs.open("ab") as handle:
                handle.truncate(self.start)
                handle.flush()
                os.fsync(handle.fileno())
        self.end = self.start

    def record(
        self, repository: PluginRepository, plugin_id: str, counts: Mapping[str, Any], at: datetime
    ) -> None:
        repository.record_batch(
            self.run_id,
            self.index,
            plugin_id=plugin_id,
            outputs_end=self.end,
            receipt={"plan": self.plan, **counts},
            at=at,
        )


def output_lines(
    index: int,
    findings: Sequence[PluginFinding],
    evidence: Sequence[PluginSourceEvidence],
    refs: Mapping[str, Path],
) -> list[dict[str, Any]]:
    """A batch's findings and evidence as a run keeps them: with the batch (from 1), the kind
    and the track's path."""

    return [
        {"batch": index + 1, "kind": "finding", "path": str(refs[item.track]), **item.document()}
        for item in findings
    ] + [
        {"batch": index + 1, "kind": "evidence", "path": str(refs[item.track]), **item.document()}
        for item in evidence
    ]


def _view_values(record: InventoryRecordModel) -> dict[str, Any]:
    return {
        "title": record.title,
        "artist": record.artist,
        "album": record.album,
        "album_artist": record.album_artist,
        "date": record.date,
        "genre": record.genre,
        "composer": record.composer,
        "producer": record.producer,
        "publisher": record.publisher,
        "track": record.track_number,
        "track_total": record.track_total,
        "disc": record.disc_number,
        "disc_total": record.disc_total,
        "length_seconds": record.duration_seconds,
        "format": Path(record.path).suffix.lstrip(".").casefold() or None,
        "bit_rate": record.bitrate,
        "has_cover": bool(record.artwork_count),
        "path": record.path,
    }


def runtime_plugin(plugin: InstalledPlugin, folder: Path) -> RuntimePlugin:
    """What the runtime is given to start ``plugin``: its folder, its reviewed component digest
    (a reviewed plugin without one never starts) and its effective grants."""

    reviewed = plugin.reviewed or {}
    component_sha256 = str(reviewed.get("component_sha256", ""))
    if plugin.origin == "reviewed" and len(component_sha256) != 64:
        raise PluginRuntimeUnavailable("This plugin's reviewed component digest is missing.")
    return RuntimePlugin(
        id=plugin.id,
        version=plugin.version,
        folder=folder,
        component_sha256=component_sha256,
        manifest=manifest_from_document(plugin.manifest),
        grants=grants_from_document(plugin.grants).effective(),
        require_os_layer=bool(reviewed.get("require_os_layer", False)),
    )


def _settings(source: SettingsSource) -> UserSettings:
    return source() if callable(source) else source


def admit_batch(
    session_factory: SessionFactory,
    plugin_id: str,
    settings: UserSettings,
    trust: TrustAuthority,
) -> InstalledPlugin:
    """The plugin as a batch may run it now: plugins on, the record enabled, a plugin in
    development only with Developer mode on, a reviewed plugin still on the reviewed list with
    the same package and component and not revoked. Refuses with
    :class:`PluginRuntimeUnavailable` in plain words."""

    if settings.plugins_allowed == "off":
        raise PluginRuntimeUnavailable(PLUGINS_OFF)
    with session_factory() as reader:
        plugin = PluginRepository(reader).get(plugin_id)
    return _admitted(plugin, settings, trust)


def _admitted(
    plugin: InstalledPlugin | None, settings: UserSettings, trust: TrustAuthority
) -> InstalledPlugin:
    """:func:`admit_batch`'s checks of a record already read (in a writer transaction, too)."""

    if settings.plugins_allowed == "off":
        raise PluginRuntimeUnavailable(PLUGINS_OFF)
    if plugin is None or plugin.state != "enabled":
        raise PluginRuntimeUnavailable(NOT_ENABLED)
    if plugin.origin == "development":
        if not settings.plugins_developer_mode:
            raise PluginRuntimeUnavailable(DEVELOPER_MODE_OFF)
        return plugin
    try:
        reviewed = trust.reviewed_list()
    except PluginTrustError as exc:
        raise PluginRuntimeUnavailable(f"The reviewed list cannot be read: {exc}") from exc
    revocation = reviewed.revocation(plugin.id, plugin.version, plugin.author_key_id)
    if revocation is not None:
        raise PluginRuntimeUnavailable(f"Revoked by the reviewed list: {revocation.reason}")
    entry = reviewed.entry(plugin.id, plugin.version)
    component = str((plugin.reviewed or {}).get("component_sha256", ""))
    if (
        entry is None
        or entry.package_sha256 != plugin.package_sha256
        or entry.component_sha256 != component
        or (plugin.author_key_id is not None and entry.author_key_id != plugin.author_key_id)
    ):
        raise PluginRuntimeUnavailable("This plugin version is no longer on the reviewed list.")
    return plugin


class PluginWritesClosed(RuntimeError):
    """This process may no longer write the database (its window is closing, or the writer
    moved to another process): the batch keeps nothing, and its run pauses to go on later."""


# Why a batch kept nothing when its process lost the database writer.
WRITES_CLOSED: Final = (
    "This window may no longer write the Library's database, so the batch kept nothing; the "
    "run pauses and Continue goes on with it."
)


def _writes_hold(writes_allowed: Callable[[], bool] | None, session: Session | None = None) -> bool:
    """Whether this process may still write (T0998): a run's writer permit checked inside
    ``session`` (the commit's own transaction, which it then holds) when it can be
    (``holds_in``), else asked."""

    if writes_allowed is None:
        return True
    holds_in = getattr(writes_allowed, "holds_in", None)
    if session is not None and callable(holds_in):
        return bool(holds_in(session))
    return bool(writes_allowed())


class BatchAuthority:
    """The authority a batch was admitted with, checked again at every safe point (see the
    module): the same checks as :func:`admit_batch`, and the record's revision unchanged.
    ``writes_allowed`` (phase 5, part 2: a run's process) is asked first at the commit's safe
    point; a process that may no longer write keeps nothing (:class:`PluginWritesClosed`)."""

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        admitted: InstalledPlugin,
        settings: SettingsSource,
        trust: TrustAuthority,
        deadline: Deadline | None = None,
        batch_seconds: int = 60,
        writes_allowed: Callable[[], bool] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._admitted = admitted
        self._settings = settings
        self._trust = trust
        self.deadline = deadline
        self._batch_seconds = batch_seconds
        self._writes_allowed = writes_allowed

    def holds(self, repository: PluginRepository | None = None) -> bool:
        """Whether the batch may still act: read in ``repository``'s transaction when given."""

        try:
            settings = _settings(self._settings)
            if repository is None:
                again = admit_batch(self._session_factory, self._admitted.id, settings, self._trust)
            else:
                again = _admitted(repository.get(self._admitted.id), settings, self._trust)
        except PluginRuntimeUnavailable:
            return False
        return again.revision == self._admitted.revision

    def check(self, repository: PluginRepository | None = None) -> None:
        if not self.holds(repository):
            raise PluginBatchFailed("authority", CHANGED_DURING_BATCH)

    def accept(self, repository: PluginRepository) -> None:
        """The commit's safe point, inside its writer transaction: this process may still
        write, and the authority and the deadline both hold, or the batch keeps nothing."""

        if not _writes_hold(self._writes_allowed, repository.session):
            raise PluginWritesClosed(WRITES_CLOSED)
        self.on_time()
        self.check(repository)

    def on_time(self) -> None:
        if self.deadline is not None and self.deadline.expired:
            raise PluginBatchFailed("timeout", timeout_reason(self._batch_seconds))


def _same_plugin(admitted: InstalledPlugin, given: InstalledPlugin) -> bool:
    return (admitted.id, admitted.version, admitted.package_sha256) == (
        given.id,
        given.version,
        given.package_sha256,
    )


def run_batch(
    session_factory: SessionFactory,
    *,
    plugin: InstalledPlugin,
    contribution: str,
    paths: Sequence[Path],
    runtime: PluginRuntime,
    settings: SettingsSource,
    run_id: str,
    folder: Path,
    options: Mapping[str, Any] | None = None,
    transport: HttpTransport | None = None,
    progress: Callable[[int, int], None] | None = None,
    clock: Callable[[], datetime] | None = None,
    session: PluginSession | None = None,
    broker: PluginBroker | None = None,
    trust: TrustAuthority | None = None,
    context: Mapping[str, Any] | None = None,
    writes_allowed: Callable[[], bool] | None = None,
    ids: Sequence[int | None] | None = None,
    ledger: BatchLedger | None = None,
) -> BatchReport:
    """Run ``contribution`` over ``paths`` (at most 50) and record its proposals (and a source's
    evidence); ``context`` joins the frame (the run, the batch's place in it, an album batch's
    album). ``writes_allowed`` (a run's process may still write the database) is checked at the
    commit's safe point and before any journal: when it says no, the batch keeps nothing and
    :class:`PluginWritesClosed` is raised (its run pauses).

    T0994: ``ids`` (a dispatched run's plan) are the library records the slots were planned
    for: a slot whose path now names another record (or none) is not sent and counts as
    skipped. Each track's view is tied to the record and file it was made from
    (:class:`~beatneat.application.plugin_proposals.TrackSnapshot`), and what the plugin sends
    for it is kept only while it is still that one. ``ledger`` (a dispatched run's) keeps the
    batch's outputs before the commit and writes its receipt, with its journals, in the
    commit's own transaction.

    ``plugin`` names the plugin and the version the run started with; the batch runs the
    record admitted now (:func:`admit_batch`). ``settings`` is read again at admission when it
    is a callable. ``session`` and ``broker`` (a run's, kept across its batches) are opened here
    when not given, and bound to this batch's admission when they are; a session opened here is
    closed when the batch ends. ``trust`` is the reviewed list's authority (the pinned keys and
    the list this release ships when ``None``)."""

    now = clock or (lambda: datetime.now(UTC))
    trust = trust or TrustAuthority()
    current_settings = _settings(settings)
    admitted = admit_batch(session_factory, plugin.id, current_settings, trust)
    if not _same_plugin(admitted, plugin):
        raise PluginRuntimeUnavailable(
            "The plugin was updated or reinstalled during the run; start the run again."
        )
    if not 1 <= len(paths) <= MAX_BATCH_TRACKS:
        raise ValueError("A plugin batch holds between 1 and 50 tracks.")
    if ids is not None and len(ids) != len(paths):
        raise ValueError("A planned batch names one record for each track.")
    try:
        manifest = manifest_from_document(admitted.manifest)
        grants = grants_from_document(admitted.grants).effective()
    except PluginManifestError as exc:
        raise PluginRuntimeUnavailable("The installed plugin's record is unreadable.") from exc
    kind = _contribution_kind(manifest, contribution)
    views: list[TrackView] = []
    tracks: dict[str, Path] = {}
    snapshots: dict[str, TrackSnapshot] = {}
    with session_factory() as reader:
        for index, path in enumerate(paths, start=1):
            record = reader.scalar(
                select(InventoryRecordModel).where(
                    InventoryRecordModel.normalized_path == normalize_path(path)
                )
            )
            if record is None:
                continue
            planned = None if ids is None else ids[index - 1]
            if planned is not None and int(record.id) != int(planned):
                continue  # another record took the planned track's path
            ref = f"t{index}"
            views.append(track_view(ref, _view_values(record), grants))
            tracks[ref] = Path(record.path)
            snapshots[ref] = TrackSnapshot.of(record)
    skipped = len(paths) - len(views)
    limits = plugin_limits(admitted, current_settings)
    started = runtime_plugin(admitted, folder)
    if broker is None:
        broker = PluginBroker(
            session_factory, plugin=admitted, transport=transport, progress=progress, clock=now
        )
    else:
        broker.rebind(admitted)
    broker.new_batch()
    authority = BatchAuthority(
        session_factory,
        admitted=admitted,
        settings=settings,
        trust=trust,
        batch_seconds=limits.batch_seconds,
        writes_allowed=writes_allowed,
    )
    broker.bind_authority(authority.holds)
    owned_session = session is None
    refusals: tuple[Refusal, ...] = ()
    refused: list[str] = []

    def counts(recorded: int, findings: int = 0, evidence: int = 0) -> dict[str, Any]:
        return {
            "tracks": len(paths),
            "skipped": skipped,
            "proposals": recorded,
            "findings": findings,
            "evidence": evidence,
            "refused_outputs": len(refused),
        }

    try:
        if session is None:
            availability = runtime.availability()
            if not availability.available:
                raise PluginRuntimeUnavailable(availability.reason)
            prepare = getattr(runtime, "prepare", None)
            if callable(prepare):
                prepare(started)  # this computer's one-time setup, before the clock starts
            deadline = Deadline(limits.batch_seconds)
            session = runtime.open(
                started,
                RuntimeLimits(
                    batch_seconds=limits.batch_seconds,
                    memory_mb=limits.memory_mb,
                    cpu_percent=current_settings.plugin_cpu_limit_percent,
                ),
                broker,
                deadline,
            )
        else:
            session.rebind(started)
            deadline = Deadline(limits.batch_seconds)
        authority.deadline = deadline
        if views or ledger is None:
            output = session.run_batch(contribution, views, dict(options or {}), deadline, context)
        else:
            output = BatchOutput()  # every slot is gone: nothing to send the plugin
        # The answer is in: is the plugin still what this batch admitted, and on time?
        authority.on_time()
        authority.check()
        hosts = set(grants.network) & set(manifest.permissions.network)
        findings, evidence, refused = _outputs(kind, output, set(tracks), hosts)
        refusals = broker.take_refusals()
        if ledger is not None:
            ledger.keep(output_lines(ledger.index, findings, evidence, tracks))
        kept = (findings, evidence)

        def also(repository: PluginRepository, recorded: int) -> None:
            """The batch's journals and its receipt, in the commit's own transaction."""

            at = now()
            _append_journals(repository, admitted, run_id, contribution, refusals, None, at)
            _append_refused_outputs(repository, admitted, run_id, contribution, refused, at)
            if ledger is not None:
                ledger.record(repository, admitted.id, counts(recorded, *map(len, kept)), at)

        if kind == "report":
            if output.proposals:
                raise PluginBatchFailed("protocol", "A report proposes nothing.")
            report = ProposalReport()
            _commit_store(
                session_factory,
                broker,
                admitted,
                now(),
                authority,
                also=None if ledger is None else also,
            )
        else:
            sink = PluginProposalSink(
                session_factory,
                plugin=admitted,
                run_id=run_id,
                settings=_settings(settings),
                clock=now,
            )
            try:
                report = sink.record(
                    contribution,
                    tracks,
                    output.proposals,
                    store_writes=broker.pending_store,
                    expected_revision=admitted.revision,
                    accept=authority.accept,
                    evidence=evidence,
                    snapshots=snapshots,
                    also=None if ledger is None else also,
                )
            except PluginStoreFull as exc:
                raise PluginBatchFailed("store", STORE_CHANGED) from exc
            broker.discard_store()  # committed with the proposals
    except PluginWritesClosed:
        # Not the plugin's failure: nothing is kept or journaled, and the run pauses.
        broker.discard_store()
        broker.take_refusals()
        if ledger is not None:
            ledger.drop()
        raise
    except PluginBatchFailed as failure:
        broker.discard_store()
        refusals = (*refusals, *broker.take_refusals())
        if ledger is not None:
            ledger.drop()
        failed_counts = {**counts(0), "failed": failure.kind, "reason": failure.reason}
        _journal_batch(
            session_factory,
            admitted,
            run_id,
            contribution,
            refusals,
            failure,
            now(),
            writes_allowed=writes_allowed,
            ledger=ledger,
            counts=failed_counts,
        )
        return BatchReport(
            tracks=len(views),
            proposals=ProposalReport(skipped=len(views)),
            failed=failure.kind,
            failure=failure.reason,
            logs=broker.logs,
            refused_requests=len(refusals),
            refs=tracks,
            revision=admitted.revision,
            slots=len(paths),
            skipped=skipped,
        )
    finally:
        if owned_session and session is not None:
            session.close()
    if ledger is None:
        _journal_batch(
            session_factory,
            admitted,
            run_id,
            contribution,
            refusals,
            None,
            now(),
            writes_allowed=writes_allowed,
        )
        _journal_outputs(
            session_factory,
            admitted,
            run_id,
            contribution,
            refused,
            now(),
            writes_allowed=writes_allowed,
        )
    return BatchReport(
        tracks=len(views),
        proposals=report,
        logs=broker.logs,
        refused_requests=len(refusals),
        findings=findings,
        evidence=evidence,
        refused_outputs=len(refused),
        refs=tracks,
        revision=admitted.revision,
        slots=len(paths),
        skipped=skipped,
    )


def _outputs(
    kind: str, output: BatchOutput, refs: set[str], hosts: set[str]
) -> tuple[tuple[PluginFinding, ...], tuple[PluginSourceEvidence, ...], list[str]]:
    """A batch's findings (a check's) and evidence (a source's), read strictly; the reasons
    of what is refused, never repeating the plugin's words."""

    refused: list[str] = []
    findings: list[PluginFinding] = []
    evidence: list[PluginSourceEvidence] = []
    for document in output.findings:
        if kind != "check":
            refused.append("Only a check sends findings.")
            continue
        try:
            findings.append(finding_from_document(document, tracks=refs))
        except PluginProposalRefused as exc:
            refused.append(str(exc))
    for document in output.evidence:
        if kind != "source":
            refused.append("Only a source sends evidence.")
            continue
        try:
            evidence.append(evidence_from_document(document, tracks=refs, hosts=hosts))
        except PluginProposalRefused as exc:
            refused.append(str(exc))
    kept_findings, extra = per_track_limited(findings, MAX_FINDINGS_PER_TRACK)
    refused += ["A track has at most five findings."] * extra
    kept_evidence, extra = per_track_limited(evidence, MAX_EVIDENCE_PER_TRACK)
    refused += ["A track has at most ten evidence items."] * extra
    return kept_findings, kept_evidence, refused


def _contribution_kind(manifest: PluginManifest, contribution: str) -> str:
    kind = next((item.kind for item in manifest.contributions if item.key == contribution), None)
    if kind is None:
        raise PluginRuntimeUnavailable("This plugin has no such contribution.")
    return kind


def finish_page(
    session_factory: SessionFactory,
    *,
    plugin: InstalledPlugin,
    contribution: str,
    session: PluginSession,
    broker: PluginBroker,
    settings: SettingsSource,
    run_id: str,
    folder: Path,
    options: Mapping[str, Any] | None = None,
    page: int = 1,
    clock: Callable[[], datetime] | None = None,
    trust: TrustAuthority | None = None,
    hold_store: bool = False,
    writes_allowed: Callable[[], bool] | None = None,
) -> FinishReport:
    """Ask the plugin to finish ``contribution`` after the run's last batch (page ``page`` of
    a report), admitted and checked like a batch. A report must send its page; a check or a
    source may keep store writes then and sends nothing else.

    T0994: ``hold_store`` (a dispatched run's finish) keeps the pages' store writes held across
    pages and commits nothing and journals nothing here: the report carries the record and
    authority the page was admitted on, and its refusals, for :func:`commit_finish`, which
    keeps the whole finish in one transaction. ``writes_allowed`` guards every journal."""

    now = clock or (lambda: datetime.now(UTC))
    trust = trust or TrustAuthority()
    current_settings = _settings(settings)
    admitted = admit_batch(session_factory, plugin.id, current_settings, trust)
    if not _same_plugin(admitted, plugin):
        raise PluginRuntimeUnavailable(
            "The plugin was updated or reinstalled during the run; start the run again."
        )
    try:
        manifest = manifest_from_document(admitted.manifest)
    except PluginManifestError as exc:
        raise PluginRuntimeUnavailable("The installed plugin's record is unreadable.") from exc
    kind = _contribution_kind(manifest, contribution)
    limits = plugin_limits(admitted, current_settings)
    broker.rebind(admitted)
    if hold_store and page > 1:
        broker.new_page()  # the finish's held store writes stay for its one commit
    else:
        broker.new_batch()
    deadline = Deadline(limits.batch_seconds)
    authority = BatchAuthority(
        session_factory,
        admitted=admitted,
        settings=settings,
        trust=trust,
        deadline=deadline,
        batch_seconds=limits.batch_seconds,
        writes_allowed=writes_allowed,
    )
    broker.bind_authority(authority.holds)
    refused: list[str] = []
    try:
        session.rebind(runtime_plugin(admitted, folder))
        output = session.finish(
            contribution,
            deadline,
            {"run": run_id, "options": dict(options or {}), "page": page},
        )
        authority.on_time()
        authority.check()
        refused += ["A plugin sends proposals, findings and evidence with its batches."] * (
            len(output.proposals) + len(output.findings) + len(output.evidence)
        )
        checked: ReportPage | None = None
        if kind == "report":
            if output.report is None:
                raise PluginBatchFailed("protocol", "A report sends its table when it finishes.")
            try:
                checked = report_page_from_document(output.report)
            except PluginProposalRefused as exc:
                raise PluginBatchFailed("protocol", str(exc)) from exc
        elif output.report is not None:
            refused.append("Only a report sends a table.")
        if not hold_store:
            _commit_store(session_factory, broker, admitted, now(), authority)
    except PluginBatchFailed as failure:
        broker.discard_store()
        refusals = broker.take_refusals()
        if hold_store:
            return FinishReport(
                failed=failure.kind,
                failure=failure.reason,
                admitted=admitted,
                authority=authority,
                refusals=refusals,
            )
        _journal_batch(
            session_factory,
            admitted,
            run_id,
            contribution,
            refusals,
            failure,
            now(),
            writes_allowed=writes_allowed,
        )
        return FinishReport(failed=failure.kind, failure=failure.reason)
    if hold_store:
        return FinishReport(
            page=checked,
            refused_outputs=len(refused),
            admitted=admitted,
            authority=authority,
            refusals=broker.take_refusals(),
            refused=tuple(refused),
        )
    _journal_batch(
        session_factory,
        admitted,
        run_id,
        contribution,
        broker.take_refusals(),
        None,
        now(),
        writes_allowed=writes_allowed,
    )
    _journal_outputs(
        session_factory,
        admitted,
        run_id,
        contribution,
        refused,
        now(),
        writes_allowed=writes_allowed,
    )
    return FinishReport(page=checked, refused_outputs=len(refused))


def commit_finish(
    session_factory: SessionFactory,
    *,
    last: FinishReport,
    broker: PluginBroker,
    run_id: str,
    contribution: str,
    refusals: Sequence[Refusal],
    refused: Sequence[str],
    ledger: BatchLedger,
    counts: Mapping[str, Any],
    publish: Callable[[InstalledPlugin], Mapping[str, Any] | None],
    at: datetime,
    writes_allowed: Callable[[], bool] | None = None,
) -> Mapping[str, Any] | None:
    """Keep a held finish (T0994) in one writer transaction: the finish's store writes, its
    journals, the report's publication and the run's finish receipt, while this process may
    still write and the finish's whole authority (its last admission's revision, so its grants)
    and its deadline hold. ``publish`` decides, with the plugin's record as it is in this
    transaction, what the run publishes (a report's ``report_written`` details, or None);
    its result is journaled and returned. Raises :class:`PluginWritesClosed` or
    :class:`~beatneat.application.plugin_runtime.PluginBatchFailed` (nothing kept)."""

    if not _writes_hold(writes_allowed):
        raise PluginWritesClosed(WRITES_CLOSED)
    admitted, authority = last.admitted, last.authority
    if admitted is None or authority is None:
        raise ValueError("A held finish carries the record it was admitted on.")
    pending = broker.pending_store
    broker.discard_store()
    published: Mapping[str, Any] | None = None
    try:
        with session_factory.begin() as writer:
            repository = PluginRepository(writer)
            authority.accept(repository)
            current = repository.get(admitted.id)
            if current is None or current.revision != admitted.revision:
                raise PluginBatchFailed("authority", CHANGED_DURING_BATCH)
            if pending:
                repository.store_apply(admitted.id, pending, at=at)
            _append_journals(repository, admitted, run_id, contribution, refusals, None, at)
            _append_refused_outputs(repository, admitted, run_id, contribution, refused, at)
            published = publish(current)
            if published is not None:
                repository.append(
                    plugin_id=admitted.id,
                    plugin_version=admitted.version,
                    event="report_written",
                    origin="host",
                    details={"run_id": run_id, "contribution": contribution, **published},
                    at=at,
                )
            ledger.record(repository, admitted.id, {**counts, "published": published}, at)
    except PluginStoreFull as exc:
        raise PluginBatchFailed("store", STORE_CHANGED) from exc
    return published


def journal_failure(
    session_factory: SessionFactory,
    *,
    plugin: InstalledPlugin,
    run_id: str,
    contribution: str,
    refusals: Sequence[Refusal],
    failure: PluginBatchFailed,
    at: datetime,
    writes_allowed: Callable[[], bool] | None = None,
    ledger: BatchLedger | None = None,
    counts: Mapping[str, Any] | None = None,
) -> None:
    """A failed finish (or batch): its journal and, for a dispatched run, its receipt, in one
    transaction, only while this process may still write."""

    _journal_batch(
        session_factory,
        plugin,
        run_id,
        contribution,
        refusals,
        failure,
        at,
        writes_allowed=writes_allowed,
        ledger=ledger,
        counts=counts,
    )


def _journal_outputs(
    session_factory: SessionFactory,
    plugin: InstalledPlugin,
    run_id: str,
    contribution: str,
    refused: Sequence[str],
    at: datetime,
    *,
    writes_allowed: Callable[[], bool] | None = None,
) -> None:
    """Refused findings, evidence and pages: the first few one by one, the rest counted (only
    while this process may still write: :class:`PluginWritesClosed` otherwise)."""

    if not refused:
        return
    if not _writes_hold(writes_allowed):
        raise PluginWritesClosed(WRITES_CLOSED)
    with session_factory.begin() as session:
        if not _writes_hold(writes_allowed, session):
            raise PluginWritesClosed(WRITES_CLOSED)
        _append_refused_outputs(
            PluginRepository(session), plugin, run_id, contribution, refused, at
        )


def _append_refused_outputs(
    repository: PluginRepository,
    plugin: InstalledPlugin,
    run_id: str,
    contribution: str,
    refused: Sequence[str],
    at: datetime,
) -> None:
    for reason in refused[:_JOURNALED_REFUSALS]:
        repository.append(
            plugin_id=plugin.id,
            plugin_version=plugin.version,
            event="output_refused",
            origin="host",
            details={"run_id": run_id, "contribution": contribution, "reason": reason},
            at=at,
        )
    if len(refused) > _JOURNALED_REFUSALS:
        repository.append(
            plugin_id=plugin.id,
            plugin_version=plugin.version,
            event="output_refused",
            origin="host",
            details={
                "run_id": run_id,
                "contribution": contribution,
                "more_refused": len(refused) - _JOURNALED_REFUSALS,
            },
            at=at,
        )


def _commit_store(
    session_factory: SessionFactory,
    broker: PluginBroker,
    admitted: InstalledPlugin,
    at: datetime,
    authority: BatchAuthority,
    *,
    also: Callable[[PluginRepository, int], None] | None = None,
) -> None:
    """A report's batch (or a finish) keeps its store writes only while its full authority and
    its deadline hold, checked in the same writer transaction, and only as one change whose
    final state fits the store. ``also`` (a dispatched run's journals and receipt) is written in
    that transaction, which then always opens."""

    pending = broker.pending_store
    broker.discard_store()
    if not pending and also is None:
        authority.on_time()
        return
    try:
        with session_factory.begin() as writer:
            repository = PluginRepository(writer)
            authority.accept(repository)
            if pending:
                repository.store_apply(admitted.id, pending, at=at)
            if also is not None:
                also(repository, 0)
    except PluginStoreFull as exc:
        raise PluginBatchFailed("store", STORE_CHANGED) from exc


def _journal_batch(
    session_factory: SessionFactory,
    plugin: InstalledPlugin,
    run_id: str,
    contribution: str,
    refusals: Sequence[Refusal],
    failure: PluginBatchFailed | None,
    at: datetime,
    *,
    writes_allowed: Callable[[], bool] | None = None,
    ledger: BatchLedger | None = None,
    counts: Mapping[str, Any] | None = None,
) -> None:
    """A batch's refused requests and its failure, journaled (with a dispatched run's receipt,
    ``ledger``, in the same transaction) only while this process may still write:
    :class:`PluginWritesClosed` otherwise, before any transaction opens."""

    if not refusals and failure is None and ledger is None:
        return
    if not _writes_hold(writes_allowed):
        raise PluginWritesClosed(WRITES_CLOSED)
    with session_factory.begin() as session:
        if not _writes_hold(writes_allowed, session):
            raise PluginWritesClosed(WRITES_CLOSED)
        repository = PluginRepository(session)
        _append_journals(repository, plugin, run_id, contribution, refusals, failure, at)
        if ledger is not None:
            ledger.record(repository, plugin.id, dict(counts or {}), at)


def _append_journals(
    repository: PluginRepository,
    plugin: InstalledPlugin,
    run_id: str,
    contribution: str,
    refusals: Sequence[Refusal],
    failure: PluginBatchFailed | None,
    at: datetime,
) -> None:
    for refusal in refusals[:_JOURNALED_REFUSALS]:
        repository.append(
            plugin_id=plugin.id,
            plugin_version=plugin.version,
            event="request_refused",
            origin="host",
            details={"run_id": run_id, "contribution": contribution, **refusal.document()},
            at=at,
        )
    if len(refusals) > _JOURNALED_REFUSALS:
        repository.append(
            plugin_id=plugin.id,
            plugin_version=plugin.version,
            event="request_refused",
            origin="host",
            details={
                "run_id": run_id,
                "contribution": contribution,
                "more_refused": len(refusals) - _JOURNALED_REFUSALS,
            },
            at=at,
        )
    if failure is not None:
        repository.append(
            plugin_id=plugin.id,
            plugin_version=plugin.version,
            event="batch_failed",
            origin="host",
            details={
                "run_id": run_id,
                "contribution": contribution,
                "kind": failure.kind,
                "reason": failure.reason,
            },
            at=at,
        )


__all__ = [
    "CHANGED_DURING_BATCH",
    "DEVELOPER_MODE_OFF",
    "MAX_BATCH_TRACKS",
    "WRITES_CLOSED",
    "BatchAuthority",
    "BatchLedger",
    "BatchReport",
    "FinishReport",
    "PluginWritesClosed",
    "admit_batch",
    "commit_finish",
    "finish_page",
    "journal_failure",
    "output_lines",
    "run_batch",
    "runtime_plugin",
]
