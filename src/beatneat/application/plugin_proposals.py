"""Plugin proposals into Review: checked, rate-limited, badged and journaled (plugins that propose).

:class:`PluginProposalSink` takes one batch of a plugin's raw proposal frames and, in one write
transaction:

0. reads the plugin's record again: it must still be enabled, the same version and, when the
   batch names one, the same revision it was admitted on (a grant, a revoke or any other change
   during the batch keeps nothing); the grants applied below are this record's;
1. reads each strictly and applies the grants (``domain/plugin_proposals``): only the granted
   fields its contribution declares, values within their limits, texts in plain words, links
   only on declared and granted hosts. A refused proposal is journaled with its reason and never
   shown;
2. applies the proposal limits: per run and per 24 hours, the lowest of the settings
   (``plugin_proposals_per_run``, ``plugin_proposals_per_day``), the reviewed list's and the
   plugin's own. Proposals over a limit are not stored and the journal says so once;
3. stores each one as an ordinary Review candidate of the reserved provider ``plugin:<id>``
   (``IdentificationReviewRepository.add_plugin_candidate``), its summary starting with the
   host-written badge ("From a plugin · Example Tag Tidy 1.2.0"), its evidence labelled with the
   plugin; and records the candidate's origin (plugin, version, package, run, contribution).

The batch's store writes, held by the broker while it ran, are committed in the same
transaction. Nothing here approves or applies anything: the proposals wait in Review, and every
automatic approval path leaves them alone (``domain/plugin_provider.is_plugin_provider``).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application.plugin_runtime import PluginBatchFailed
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plugin_repository import (
    InstalledPlugin,
    PluginRepository,
    ProposalOrigin,
    StoredEvidence,
)
from beatneat.db.repositories import normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import EvidenceItem
from beatneat.domain.plugin_manifest import (
    PluginLimits,
    PluginManifestError,
    effective_limits,
    grants_from_document,
    manifest_from_document,
)
from beatneat.domain.plugin_outputs import PluginSourceEvidence
from beatneat.domain.plugin_proposals import (
    PluginProposal,
    PluginProposalRefused,
    check_proposal,
    proposal_from_document,
)
from beatneat.domain.plugin_provider import (
    PLUGIN_EVIDENCE_KIND,
    origin_badge,
    proposal_summary,
)

_RUN_ID: Final = re.compile(r"^[0-9A-Za-z_-]{1,64}$")
CHANGED_DURING_BATCH: Final = (
    "The plugin's permissions, its review or the plugin settings changed during the batch, so "
    "nothing it sent was kept."
)
# At most this many refusals are journaled one by one per batch; the rest are counted.
_JOURNALED_REFUSALS: Final = 20
_SKIP_WORDS: Final[Mapping[str, str]] = {
    "approved": "The track's proposal is already approved.",
    "unavailable": "The track's file is unavailable.",
    "waiting": "This plugin's earlier proposal for the track is still waiting in Review.",
    "no_title": "The track has no title the proposal could keep.",
    "no_artist": "The track has no artist the proposal could keep.",
    "unknown_track": "The proposal names a track this run did not send.",
    "removed": "The track is no longer in the library.",
    "source_changed": "The track changed, or another file took its place, after it was read.",
}


@dataclass(frozen=True, slots=True)
class ProposalReport:
    """What one batch of proposals did."""

    recorded: int = 0
    refused: int = 0
    skipped: int = 0
    limited: int = 0
    candidate_ids: tuple[str, ...] = ()
    refusals: tuple[str, ...] = ()
    skips: Mapping[str, int] = field(default_factory=dict)
    # A source's evidence kept for its tracks (phase 5, part 2: Deep Research reads it).
    evidence: int = 0

    def document(self) -> dict[str, Any]:
        return {
            "recorded": self.recorded,
            "refused": self.refused,
            "skipped": self.skipped,
            "limited": self.limited,
            "candidate_ids": list(self.candidate_ids),
            "skips": dict(self.skips),
            "evidence": self.evidence,
            "media_changed": False,
        }


@dataclass(frozen=True, slots=True)
class TrackSnapshot:
    """The library record a batch's view of a track was made from (T0994): its identity and the
    file's size and modification time then. What the plugin sent for the track is kept only
    while the record is still that one, unchanged."""

    inventory_id: int
    size_bytes: int
    modified_time_ns: int

    @classmethod
    def of(cls, record: InventoryRecordModel) -> TrackSnapshot:
        return cls(int(record.id), int(record.size_bytes), int(record.modified_time_ns))

    def holds(self, record: InventoryRecordModel | None) -> bool:
        return record is not None and TrackSnapshot.of(record) == self


# Why a track's output was left out: the record changed since the batch read it.
SOURCE_CHANGED: Final = "source_changed"


def plugin_limits(plugin: InstalledPlugin, settings: UserSettings) -> PluginLimits:
    """A plugin's effective limits: the settings, lowered by its reviewed and own limits."""

    reviewed_limits = (plugin.reviewed or {}).get("limits", {})
    return effective_limits(
        per_run=settings.plugin_proposals_per_run,
        per_day=settings.plugin_proposals_per_day,
        batch_seconds=settings.plugin_batch_time_limit_seconds,
        memory_mb=settings.plugin_memory_limit_mb,
        lower=(
            reviewed_limits if isinstance(reviewed_limits, Mapping) else {},
            plugin.limits,
        ),
    )


class PluginProposalSink:
    """Record one plugin run's proposals into Review."""

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        plugin: InstalledPlugin,
        run_id: str,
        settings: UserSettings,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if _RUN_ID.fullmatch(run_id) is None:
            raise ValueError("A plugin run id is letters, digits, '-' and '_'.")
        self._session_factory = session_factory
        self._plugin = plugin
        self._run_id = run_id
        self._settings = settings
        self._clock = clock or (lambda: datetime.now(UTC))

    def record(
        self,
        contribution_key: str,
        tracks: Mapping[str, Path],
        documents: Sequence[object],
        *,
        store_writes: Mapping[str, Any] | None = None,
        expected_revision: int | None = None,
        accept: Callable[[PluginRepository], None] | None = None,
        evidence: Sequence[PluginSourceEvidence] = (),
        snapshots: Mapping[str, TrackSnapshot] | None = None,
        also: Callable[[PluginRepository, int], None] | None = None,
    ) -> ProposalReport:
        """Check and store ``documents`` (raw proposal frames) for the run's ``tracks``
        (run reference to path), and the batch's ``store_writes``, in one transaction.

        ``expected_revision``: the plugin record's revision the batch was admitted on; another
        revision now refuses the whole batch (:class:`PluginBatchFailed`, ``authority``).
        ``accept`` (the host's ``BatchAuthority.accept``) is the commit's safe point, called in
        the transaction: the batch's full authority and its deadline. The store writes are one
        change whose final state must fit (:class:`PluginStoreFull` refuses the whole batch).

        ``evidence`` (a source's, read strictly by the host) is kept in the same transaction as
        each track's newest evidence from this plugin and contribution (``plugin_evidence``),
        a link only on a host the record grants now.

        ``snapshots`` (T0994: run reference to the record the batch's view was made from): a
        proposal or evidence item is kept only while its track is still that record, unchanged
        (else it is skipped as ``source_changed``), so nothing lands on another record that took
        the path. ``also`` (the host's: the batch's journals and its receipt) runs last, in the
        same transaction, with the number of proposals recorded."""

        if self._settings.plugins_allowed == "off":
            raise PluginManifestError("Plugins are off in Settings > Plugins.")
        now = self._clock()
        recorded: list[str] = []
        refusals: list[str] = []
        skips: dict[str, int] = {}
        limited = 0
        with self._session_factory.begin() as session:
            repository = PluginRepository(session)
            current = repository.get(self._plugin.id)
            if (
                current is None
                or current.state != "enabled"
                or current.version != self._plugin.version
            ):
                raise PluginManifestError("This plugin is not enabled.")
            if expected_revision is not None and current.revision != expected_revision:
                raise PluginBatchFailed("authority", CHANGED_DURING_BATCH)
            if accept is not None:
                accept(repository)
            # The grants are the record's as it is now, inside this transaction.
            plugin = current
            try:
                manifest = manifest_from_document(plugin.manifest)
                grants = grants_from_document(plugin.grants).effective()
            except PluginManifestError as exc:
                raise PluginManifestError("The installed plugin's record is unreadable.") from exc
            contribution = next(
                (item for item in manifest.contributions if item.key == contribution_key), None
            )
            if contribution is None or contribution.kind == "report":
                raise PluginManifestError("This contribution does not send proposals.")
            reviewed_fields = set(
                ((plugin.reviewed or {}).get("permissions") or {}).get("propose_tags", [])
            )
            allowed = set(grants.propose_tags) & set(contribution.proposes)
            if plugin.origin == "reviewed":
                allowed &= reviewed_fields
            hosts = set(grants.network) & set(manifest.permissions.network)
            limits = plugin_limits(plugin, self._settings)
            repository.store_apply(plugin.id, dict(store_writes or {}), at=now)
            kept_evidence = _keep_evidence(
                session,
                repository,
                plugin,
                self._run_id,
                contribution.key,
                tracks,
                evidence,
                hosts,
                now,
                snapshots,
            )
            reviews = IdentificationReviewRepository(session, settings=self._settings)
            run_count = repository.proposals_in_run(self._run_id)
            day_count = repository.proposals_in_last_day(plugin.id, now)
            badge_name, badge_version = plugin.name, plugin.version
            for document in documents:
                try:
                    proposal = proposal_from_document(document)
                except PluginProposalRefused as exc:
                    refusals.append(str(exc))
                    continue
                path = tracks.get(proposal.track)
                if path is None:
                    skips["unknown_track"] = skips.get("unknown_track", 0) + 1
                    continue
                inventory = session.scalar(
                    select(InventoryRecordModel).where(
                        InventoryRecordModel.normalized_path == normalize_path(path)
                    )
                )
                if inventory is None:
                    skips["removed"] = skips.get("removed", 0) + 1
                    continue
                snapshot = None if snapshots is None else snapshots.get(proposal.track)
                if snapshots is not None and (snapshot is None or not snapshot.holds(inventory)):
                    skips[SOURCE_CHANGED] = skips.get(SOURCE_CHANGED, 0) + 1
                    continue
                try:
                    checked = check_proposal(
                        proposal,
                        allowed_fields=allowed,
                        hosts=hosts,
                        current=_current_values(inventory),
                    )
                except PluginProposalRefused as exc:
                    refusals.append(str(exc))
                    continue
                if run_count >= limits.proposals_per_run or day_count >= limits.proposals_per_day:
                    limited += 1
                    continue
                outcome = reviews.add_plugin_candidate(
                    path,
                    provider=plugin.provider,
                    summary=proposal_summary(badge_name, badge_version, checked.reason),
                    values=checked.fields,
                    evidence=_evidence(plugin, checked, now),
                    retrieved_at=now,
                )
                if outcome.candidate_id is None:
                    reason = outcome.skipped or "skipped"
                    skips[reason] = skips.get(reason, 0) + 1
                    continue
                repository.record_origin(
                    ProposalOrigin(
                        candidate_id=outcome.candidate_id,
                        inventory_record_id=inventory.id,
                        plugin_id=plugin.id,
                        plugin_version=plugin.version,
                        package_sha256=plugin.package_sha256,
                        run_id=self._run_id,
                        contribution=contribution.key,
                        fields=tuple(checked.fields),
                        recorded_at=now,
                    )
                )
                recorded.append(outcome.candidate_id)
                run_count += 1
                day_count += 1
            for reason in refusals[:_JOURNALED_REFUSALS]:
                repository.append(
                    plugin_id=plugin.id,
                    plugin_version=plugin.version,
                    event="proposal_refused",
                    origin="host",
                    details={
                        "run_id": self._run_id,
                        "contribution": contribution.key,
                        "reason": reason,
                    },
                    at=now,
                )
            if len(refusals) > _JOURNALED_REFUSALS:
                repository.append(
                    plugin_id=plugin.id,
                    plugin_version=plugin.version,
                    event="proposal_refused",
                    origin="host",
                    details={
                        "run_id": self._run_id,
                        "contribution": contribution.key,
                        "more_refused": len(refusals) - _JOURNALED_REFUSALS,
                    },
                    at=now,
                )
            if limited:
                repository.append(
                    plugin_id=plugin.id,
                    plugin_version=plugin.version,
                    event="rate_limited",
                    origin="host",
                    details={
                        "run_id": self._run_id,
                        "contribution": contribution.key,
                        "not_recorded": limited,
                        "proposals_per_run": limits.proposals_per_run,
                        "proposals_per_day": limits.proposals_per_day,
                    },
                    at=now,
                )
            if recorded or skips:
                repository.append(
                    plugin_id=plugin.id,
                    plugin_version=plugin.version,
                    event="proposals_recorded",
                    origin="host",
                    details={
                        "run_id": self._run_id,
                        "contribution": contribution.key,
                        "recorded": len(recorded),
                        "candidate_ids": recorded[:100],
                        "skipped": dict(skips),
                        "badge": origin_badge(badge_name, badge_version),
                    },
                    at=now,
                )
            if also is not None:
                also(repository, len(recorded))
        return ProposalReport(
            evidence=kept_evidence,
            recorded=len(recorded),
            refused=len(refusals),
            skipped=sum(skips.values()),
            limited=limited,
            candidate_ids=tuple(recorded),
            refusals=tuple(refusals),
            skips=skips,
        )


def skip_words(reason: str) -> str:
    """A skip reason in plain words."""

    return _SKIP_WORDS.get(reason, "The proposal was left out.")


def _current_values(inventory: InventoryRecordModel) -> dict[str, object]:
    return {
        "title": inventory.title,
        "artist": inventory.artist,
        "album": inventory.album,
        "album_artist": inventory.album_artist,
        "date": inventory.date,
        "genre": inventory.genre,
        "composer": inventory.composer,
        "producer": inventory.producer,
        "publisher": inventory.publisher,
        "track": inventory.track_number,
        "disc": inventory.disc_number,
    }


def _evidence(
    plugin: InstalledPlugin, proposal: PluginProposal, now: datetime
) -> tuple[EvidenceItem, ...]:
    """The host-written evidence: the plugin's reason first, then its own items, every one of
    the plugin kind and labelled with the plugin (shown, never scored)."""

    source = plugin.provider
    items = [
        EvidenceItem(
            source=source,
            kind=PLUGIN_EVIDENCE_KIND,
            supports=True,
            weight=0.0,
            summary=f"Proposed by the plugin {plugin.name} {plugin.version}: {proposal.reason}",
            source_url=None,
            retrieved_at=now,
        )
    ]
    items += [
        EvidenceItem(
            source=source,
            kind=PLUGIN_EVIDENCE_KIND,
            supports=item.supports,
            weight=item.weight,
            summary=item.summary,
            source_url=item.url,
            retrieved_at=now,
        )
        for item in proposal.evidence
    ]
    return tuple(items)


def _keep_evidence(
    session: Session,
    repository: PluginRepository,
    plugin: InstalledPlugin,
    run_id: str,
    contribution: str,
    tracks: Mapping[str, Path],
    evidence: Sequence[PluginSourceEvidence],
    hosts: set[str],
    now: datetime,
    snapshots: Mapping[str, TrackSnapshot] | None = None,
) -> int:
    """A source batch's evidence kept as each track's newest from this plugin and contribution
    (inside the batch's writer transaction); a link on a host no longer granted is dropped, and
    a track the library no longer holds, or that is no longer the record (or file) the batch
    read (``snapshots``), keeps nothing."""

    by_track: dict[str, list[StoredEvidence]] = {}
    granted = {host.casefold() for host in hosts}
    for item in evidence:
        url = item.url
        if url is not None and (urlsplit(url).hostname or "").casefold() not in granted:
            url = None
        by_track.setdefault(item.track, []).append(
            StoredEvidence(
                field=item.field,
                supports=item.supports,
                weight=item.weight,
                summary=item.summary,
                source_url=url,
            )
        )
    kept = 0
    for ref, items in by_track.items():
        path = tracks.get(ref)
        if path is None:
            continue
        record = session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(path)
            )
        )
        if record is None:
            continue
        if snapshots is not None:
            snapshot = snapshots.get(ref)
            if snapshot is None or not snapshot.holds(record):
                continue
        kept += repository.replace_evidence(
            plugin,
            run_id=run_id,
            contribution=contribution,
            inventory_record_id=int(record.id),
            items=items,
            at=now,
        )
    return kept


__all__ = [
    "CHANGED_DURING_BATCH",
    "SOURCE_CHANGED",
    "PluginProposalSink",
    "ProposalReport",
    "TrackSnapshot",
    "plugin_limits",
    "skip_words",
]
