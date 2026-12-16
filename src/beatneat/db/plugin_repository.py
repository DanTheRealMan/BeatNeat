"""Installed plugins, the plugin journal, plugin proposal origins and each plugin's store
(migration 0140).

The ``plugins`` table holds one row per plugin id with its current state and a ``revision``
that every save raises (:meth:`PluginRepository.save` refuses a save made against an older
revision); ``plugin_journal`` and ``plugin_candidate_origins`` are append-only, and their
triggers refuse an update or a delete from any SQL, so the repository and the database guard
agree. ``plugin_confirmations`` holds each preview's confirmation, used at most once and
before it expires (:meth:`PluginRepository.use_confirmation`). ``plugin_store`` is the small
key-value store the broker keeps for a running plugin (at most 1 MiB, 1,000 keys and 256 KiB a
value; the limits are checked here, the shape of each row by the table). ``plugin_evidence``
holds each track's newest evidence from each plugin's source (a later batch replaces it), which
Deep Research shows with the plugin's name. ``plugin_run_batches`` holds a dispatched run's
receipts, one per finished batch, written with the batch's commit (append-only).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal

from sqlalchemy import RowMapping, text
from sqlalchemy.orm import Session

from beatneat.domain.plugin_provider import plugin_provider

PluginOrigin = Literal["reviewed", "development"]
PluginState = Literal["enabled", "disabled", "needs_update", "revoked", "removed"]
Approval = Literal["one_at_a_time", "also_in_bulk"]
JournalOrigin = Literal["desktop", "automation", "host"]
JOURNAL_EVENTS: Final = frozenset(
    {
        "installed",
        "updated",
        "enabled",
        "disabled",
        "granted",
        "revoked",
        "audio_network_granted",
        "audio_network_revoked",
        "removed",
        "proposals_recorded",
        "proposals_withdrawn",
        "proposal_refused",
        "rate_limited",
        "request_refused",
        "trust_failed",
        "batch_failed",
        "output_refused",
        "report_written",
    }
)
# Each plugin's key-value store: at most 1 MiB in all and 1,000 keys; one value at most 256 KiB.
STORE_TOTAL_BYTES: Final = 1024 * 1024
STORE_MAX_KEYS: Final = 1000
STORE_VALUE_BYTES: Final = 256 * 1024


class PluginStoreFull(ValueError):
    """A store write over the plugin's store limits, in plain words."""


class PluginRecordChanged(ValueError):
    """A save made against a revision of the plugin that is no longer the current one."""


class PluginConfirmationRefused(ValueError):
    """A confirmation that is unknown, used, expired or given for something else."""


MAX_DETAILS_BYTES: Final = 16_384
_TIME_FORMAT: Final = "%Y-%m-%d %H:%M:%S.%f"


def stored_time(value: datetime) -> str:
    """A timezone-aware time as the plugin tables store it (UTC, microseconds)."""

    if value.tzinfo is None:
        raise ValueError("Plugin times are timezone-aware.")
    return value.astimezone(UTC).strftime(_TIME_FORMAT)


def _read_time(value: object) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    return datetime.strptime(str(value), _TIME_FORMAT).replace(tzinfo=UTC)


def _json(value: Mapping[str, Any] | Sequence[Any]) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True, slots=True)
class InstalledPlugin:
    """One plugin installed on this computer, as the ``plugins`` table holds it."""

    id: str
    name: str
    version: str
    origin: PluginOrigin
    state: PluginState
    approval: Approval
    package_sha256: str
    manifest: Mapping[str, Any]
    grants: Mapping[str, Any]
    limits: Mapping[str, Any]
    installed_at: datetime
    updated_at: datetime
    state_reason: str | None = None
    author_key_id: str | None = None
    install_path: str | None = None
    reviewed: Mapping[str, Any] | None = None
    # The SHA-256 of the signed file list (FILES) the package was installed with.
    files_sha256: str | None = None
    # Raised by every save (0: never saved).
    revision: int = 0

    @property
    def provider(self) -> str:
        return plugin_provider(self.id)

    def with_state(
        self, state: PluginState, *, reason: str | None, at: datetime
    ) -> InstalledPlugin:
        return replace(self, state=state, state_reason=reason, updated_at=at)


@dataclass(frozen=True, slots=True)
class JournalEntry:
    """One plugin journal entry."""

    id: int
    recorded_at: datetime
    plugin_id: str
    plugin_version: str
    event: str
    origin: JournalOrigin
    details: Mapping[str, Any]
    confirmation_id: str | None = None

    def document(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "recorded_at": self.recorded_at.isoformat(),
            "plugin_id": self.plugin_id,
            "plugin_version": self.plugin_version,
            "event": self.event,
            "origin": self.origin,
            "confirmation_id": self.confirmation_id,
            "details": dict(self.details),
        }


@dataclass(frozen=True, slots=True)
class ProposalOrigin:
    """Where one plugin-proposed Review candidate came from."""

    candidate_id: str
    inventory_record_id: int
    plugin_id: str
    plugin_version: str
    package_sha256: str
    run_id: str
    contribution: str
    fields: tuple[str, ...]
    recorded_at: datetime


@dataclass(frozen=True, slots=True)
class StoredEvidence:
    """One evidence item a plugin's source sent for a track (``plugin_evidence``): shown with
    the plugin's name, never a kind of evidence. The plugin fields are filled when read."""

    field: str
    supports: bool
    weight: float
    summary: str
    source_url: str | None = None
    plugin_id: str = ""
    plugin_name: str = ""
    plugin_version: str = ""
    contribution: str = ""
    run_id: str = ""
    recorded_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class BatchReceipt:
    """One finished batch of a dispatched plugin run (``plugin_run_batches``): how far the
    run's outputs hold it and its counts (``receipt``)."""

    batch: int
    outputs_end: int
    receipt: Mapping[str, Any]


_PLUGIN_COLUMNS: Final = (
    "id, name, version, origin, state, state_reason, approval, package_sha256, author_key_id, "
    "install_path, manifest_json, grants_json, limits_json, reviewed_json, files_sha256, "
    "revision, installed_at, updated_at"
)
# How long a preview's confirmation may be used.
CONFIRMATION_SECONDS: Final = 600
ConfirmationOperation = Literal["install", "update", "permissions", "remove"]


class PluginRepository:
    """Reads and writes the plugin tables inside the caller's transaction."""

    def __init__(self, session: Session) -> None:
        self._session = session

    @property
    def session(self) -> Session:
        """The caller's session (T0998: a writer permit reads the lease row in it)."""

        return self._session

    # -- installed plugins -----------------------------------------------------------------

    def get(self, plugin_id: str) -> InstalledPlugin | None:
        row = (
            self._session.execute(
                text(f"SELECT {_PLUGIN_COLUMNS} FROM plugins WHERE id = :id"),  # nosec B608 # fixed column list
                {"id": plugin_id},
            )
            .mappings()
            .first()
        )
        return None if row is None else _plugin(row)

    def list_plugins(self, *, include_removed: bool = True) -> list[InstalledPlugin]:
        rows = (
            self._session.execute(
                text(f"SELECT {_PLUGIN_COLUMNS} FROM plugins ORDER BY name, id")  # nosec B608 # fixed column list
            )
            .mappings()
            .all()
        )
        plugins = [_plugin(row) for row in rows]
        return [item for item in plugins if include_removed or item.state != "removed"]

    def save(
        self, plugin: InstalledPlugin, *, expected_revision: int | None = None
    ) -> InstalledPlugin:
        """Insert ``plugin`` or replace its current row (the journal keeps the history), at the
        next revision; ``expected_revision`` (0: no row yet) must be the current one, else
        :class:`PluginRecordChanged`. The saved record, with its new revision."""

        current = self._session.execute(
            text("SELECT revision FROM plugins WHERE id = :id"), {"id": plugin.id}
        ).scalar_one_or_none()
        current_revision = 0 if current is None else int(current)
        if expected_revision is not None and expected_revision != current_revision:
            raise PluginRecordChanged("The plugin changed meanwhile. Preview again.")
        saved = replace(plugin, revision=current_revision + 1)
        values = {
            "id": plugin.id,
            "name": plugin.name,
            "version": plugin.version,
            "origin": plugin.origin,
            "state": plugin.state,
            "state_reason": plugin.state_reason,
            "approval": plugin.approval,
            "package_sha256": plugin.package_sha256,
            "author_key_id": plugin.author_key_id,
            "install_path": plugin.install_path,
            "manifest_json": _json(plugin.manifest),
            "grants_json": _json(plugin.grants),
            "limits_json": _json(plugin.limits),
            "reviewed_json": None if plugin.reviewed is None else _json(plugin.reviewed),
            "files_sha256": plugin.files_sha256,
            "revision": saved.revision,
            "installed_at": stored_time(plugin.installed_at),
            "updated_at": stored_time(plugin.updated_at),
        }
        self._session.execute(
            text(
                "INSERT INTO plugins (id, name, version, origin, state, state_reason, approval, "
                "package_sha256, author_key_id, install_path, manifest_json, grants_json, "
                "limits_json, reviewed_json, files_sha256, revision, installed_at, updated_at) "
                "VALUES (:id, :name, :version, :origin, :state, :state_reason, :approval, "
                ":package_sha256, :author_key_id, :install_path, :manifest_json, :grants_json, "
                ":limits_json, :reviewed_json, :files_sha256, :revision, :installed_at, "
                ":updated_at) ON CONFLICT(id) DO UPDATE SET "
                "name = excluded.name, version = excluded.version, origin = excluded.origin, "
                "state = excluded.state, state_reason = excluded.state_reason, "
                "approval = excluded.approval, package_sha256 = excluded.package_sha256, "
                "author_key_id = excluded.author_key_id, install_path = excluded.install_path, "
                "manifest_json = excluded.manifest_json, grants_json = excluded.grants_json, "
                "limits_json = excluded.limits_json, reviewed_json = excluded.reviewed_json, "
                "files_sha256 = excluded.files_sha256, revision = excluded.revision, "
                "installed_at = excluded.installed_at, updated_at = excluded.updated_at"
            ),
            values,
        )
        return saved

    def revision(self, plugin_id: str) -> int:
        """The plugin's current revision (0 when it has no row)."""

        value = self._session.execute(
            text("SELECT revision FROM plugins WHERE id = :id"), {"id": plugin_id}
        ).scalar_one_or_none()
        return 0 if value is None else int(value)

    # -- confirmations ---------------------------------------------------------------------

    def issue_confirmation(
        self,
        confirmation_id: str,
        *,
        plugin_id: str,
        operation: ConfirmationOperation,
        binding_sha256: str,
        revision: int,
        at: datetime,
        seconds: int = CONFIRMATION_SECONDS,
    ) -> datetime:
        """Store a preview's confirmation; when it expires. Expired ones are pruned."""

        self._session.execute(
            text("DELETE FROM plugin_confirmations WHERE expires_at < :before"),
            {"before": stored_time(at - timedelta(days=1))},
        )
        expires = at + timedelta(seconds=seconds)
        self._session.execute(
            text(
                "INSERT INTO plugin_confirmations (confirmation_id, plugin_id, operation, "
                "binding_sha256, revision, issued_at, expires_at, used_at) VALUES (:id, "
                ":plugin_id, :operation, :binding, :revision, :issued, :expires, NULL)"
            ),
            {
                "id": confirmation_id,
                "plugin_id": plugin_id,
                "operation": operation,
                "binding": binding_sha256,
                "revision": revision,
                "issued": stored_time(at),
                "expires": stored_time(expires),
            },
        )
        return expires

    def use_confirmation(
        self,
        confirmation_id: str,
        *,
        plugin_id: str,
        operation: ConfirmationOperation,
        binding_sha256: str,
        revision: int,
        at: datetime,
        consume: bool = True,
    ) -> None:
        """Use ``confirmation_id`` once: it must be this operation's on this plugin, for
        exactly this binding and this revision, unused and unexpired; else
        :class:`PluginConfirmationRefused` in plain words. With ``consume`` False it is only
        checked (an execute's check before it unpacks anything)."""

        row = (
            self._session.execute(
                text(
                    "SELECT plugin_id, operation, binding_sha256, revision, expires_at, used_at "
                    "FROM plugin_confirmations WHERE confirmation_id = :id"
                ),
                {"id": confirmation_id},
            )
            .mappings()
            .first()
        )
        if row is None or row["plugin_id"] != plugin_id or row["operation"] != operation:
            raise PluginConfirmationRefused(
                "This confirmation is not one a preview gave. Preview again."
            )
        if row["used_at"] is not None:
            raise PluginConfirmationRefused("This confirmation was used already. Preview again.")
        if _read_time(row["expires_at"]) < at:
            raise PluginConfirmationRefused("This confirmation has expired. Preview again.")
        if row["binding_sha256"] != binding_sha256 or int(row["revision"]) != revision:
            raise PluginConfirmationRefused(
                "The plugin, its review, the folder or the chosen permissions changed since the "
                "preview. Preview again."
            )
        if not consume:
            return
        self._session.execute(
            text(
                "UPDATE plugin_confirmations SET used_at = :at "
                "WHERE confirmation_id = :id AND used_at IS NULL"
            ),
            {"id": confirmation_id, "at": stored_time(at)},
        )

    # -- the journal -----------------------------------------------------------------------

    def append(
        self,
        *,
        plugin_id: str,
        plugin_version: str,
        event: str,
        origin: JournalOrigin,
        details: Mapping[str, Any],
        at: datetime,
        confirmation_id: str | None = None,
    ) -> None:
        if event not in JOURNAL_EVENTS:
            raise ValueError(f"Unknown plugin journal event: {event}")
        document = _json(details)
        if len(document.encode("utf-8")) > MAX_DETAILS_BYTES:
            document = _json({"truncated": True, "event": event})
        self._session.execute(
            text(
                "INSERT INTO plugin_journal (recorded_at, plugin_id, plugin_version, event, "
                "origin, confirmation_id, details_json) VALUES (:at, :plugin_id, :version, "
                ":event, :origin, :confirmation_id, :details)"
            ),
            {
                "at": stored_time(at),
                "plugin_id": plugin_id,
                "version": plugin_version,
                "event": event,
                "origin": origin,
                "confirmation_id": confirmation_id,
                "details": document,
            },
        )

    def journal(
        self, *, plugin_id: str | None = None, limit: int = 100, offset: int = 0
    ) -> tuple[list[JournalEntry], int]:
        """The newest entries first, and how many there are."""

        where = "" if plugin_id is None else "WHERE plugin_id = :plugin_id"
        parameters: dict[str, object] = {"limit": limit, "offset": offset, "plugin_id": plugin_id}
        rows = (
            self._session.execute(
                text(
                    "SELECT id, recorded_at, plugin_id, plugin_version, event, origin, "
                    f"confirmation_id, details_json FROM plugin_journal {where} "  # nosec B608 # a fixed WHERE or none
                    "ORDER BY id DESC LIMIT :limit OFFSET :offset"
                ),
                parameters,
            )
            .mappings()
            .all()
        )
        total = int(
            self._session.execute(
                text(f"SELECT COUNT(*) FROM plugin_journal {where}"),  # nosec B608 # a fixed WHERE or none
                parameters,
            ).scalar_one()
        )
        return [
            JournalEntry(
                id=int(row["id"]),
                recorded_at=_read_time(row["recorded_at"]),
                plugin_id=str(row["plugin_id"]),
                plugin_version=str(row["plugin_version"]),
                event=str(row["event"]),
                origin=row["origin"],
                confirmation_id=row["confirmation_id"],
                details=json.loads(str(row["details_json"])),
            )
            for row in rows
        ], total

    # -- proposal origins ------------------------------------------------------------------

    def record_origin(self, origin: ProposalOrigin) -> None:
        self._session.execute(
            text(
                "INSERT INTO plugin_candidate_origins (candidate_id, inventory_record_id, "
                "plugin_id, plugin_version, package_sha256, run_id, contribution, fields_json, "
                "recorded_at) VALUES (:candidate_id, :inventory_record_id, :plugin_id, "
                ":plugin_version, :package_sha256, :run_id, :contribution, :fields, "
                ":recorded_at)"
            ),
            {
                "candidate_id": origin.candidate_id,
                "inventory_record_id": origin.inventory_record_id,
                "plugin_id": origin.plugin_id,
                "plugin_version": origin.plugin_version,
                "package_sha256": origin.package_sha256,
                "run_id": origin.run_id,
                "contribution": origin.contribution,
                "fields": _json(list(origin.fields)),
                "recorded_at": stored_time(origin.recorded_at),
            },
        )

    def origin_of(self, candidate_id: str) -> ProposalOrigin | None:
        row = (
            self._session.execute(
                text(
                    "SELECT candidate_id, inventory_record_id, plugin_id, plugin_version, "
                    "package_sha256, run_id, contribution, fields_json, recorded_at "
                    "FROM plugin_candidate_origins WHERE candidate_id = :candidate_id"
                ),
                {"candidate_id": candidate_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        return ProposalOrigin(
            candidate_id=str(row["candidate_id"]),
            inventory_record_id=int(row["inventory_record_id"]),
            plugin_id=str(row["plugin_id"]),
            plugin_version=str(row["plugin_version"]),
            package_sha256=str(row["package_sha256"]),
            run_id=str(row["run_id"]),
            contribution=str(row["contribution"]),
            fields=tuple(json.loads(str(row["fields_json"]))),
            recorded_at=_read_time(row["recorded_at"]),
        )

    def proposals_in_run(self, run_id: str) -> int:
        return int(
            self._session.execute(
                text("SELECT COUNT(*) FROM plugin_candidate_origins WHERE run_id = :run_id"),
                {"run_id": run_id},
            ).scalar_one()
        )

    def proposals_since(self, plugin_id: str, since: datetime) -> int:
        return int(
            self._session.execute(
                text(
                    "SELECT COUNT(*) FROM plugin_candidate_origins "
                    "WHERE plugin_id = :plugin_id AND recorded_at >= :since"
                ),
                {"plugin_id": plugin_id, "since": stored_time(since)},
            ).scalar_one()
        )

    def proposals_in_last_day(self, plugin_id: str, now: datetime) -> int:
        """The plugin's proposals in the 24 hours before ``now`` (the daily limit's window)."""

        return self.proposals_since(plugin_id, now - timedelta(days=1))

    # -- each plugin's key-value store ------------------------------------------------------

    def store_get(self, plugin_id: str, key: str) -> Any:
        """The stored JSON value of ``key``, or ``None``."""

        value = self._session.execute(
            text("SELECT value_json FROM plugin_store WHERE plugin_id = :plugin_id AND key = :key"),
            {"plugin_id": plugin_id, "key": key},
        ).scalar_one_or_none()
        return None if value is None else json.loads(str(value))

    def store_sizes(self, plugin_id: str) -> dict[str, int]:
        """Each stored key's size as the limits count it (the key and its JSON value)."""

        rows = self._session.execute(
            text(
                "SELECT key, length(CAST(key AS BLOB)) + length(CAST(value_json AS BLOB)) "
                "FROM plugin_store WHERE plugin_id = :plugin_id"
            ),
            {"plugin_id": plugin_id},
        ).all()
        return {str(key): int(size) for key, size in rows}

    def store_set(self, plugin_id: str, key: str, value: Any, *, at: datetime) -> None:
        """Store ``value`` (JSON) under ``key``; ``None`` deletes it. Refuses a write over the
        store's limits (:class:`PluginStoreFull`)."""

        if value is None:
            self._session.execute(
                text("DELETE FROM plugin_store WHERE plugin_id = :plugin_id AND key = :key"),
                {"plugin_id": plugin_id, "key": key},
            )
            return
        document = store_document(value)
        size = len(document.encode("utf-8"))
        if size > STORE_VALUE_BYTES:
            raise PluginStoreFull("A stored value is at most 256 KiB.")
        row = self._session.execute(
            text(
                "SELECT COUNT(*), COALESCE(SUM(length(CAST(key AS BLOB)) + "
                "length(CAST(value_json AS BLOB))), 0) FROM plugin_store "
                "WHERE plugin_id = :plugin_id AND key != :key"
            ),
            {"plugin_id": plugin_id, "key": key},
        ).one()
        if int(row[0]) >= STORE_MAX_KEYS:
            raise PluginStoreFull("The plugin's store holds at most 1,000 keys.")
        if int(row[1]) + size + len(key.encode("utf-8")) > STORE_TOTAL_BYTES:
            raise PluginStoreFull("The plugin's store holds at most 1 MiB.")
        self._session.execute(
            text(
                "INSERT INTO plugin_store (plugin_id, key, value_json, updated_at) "
                "VALUES (:plugin_id, :key, :value, :at) ON CONFLICT(plugin_id, key) DO UPDATE "
                "SET value_json = excluded.value_json, updated_at = excluded.updated_at"
            ),
            {"plugin_id": plugin_id, "key": key, "value": document, "at": stored_time(at)},
        )

    def store_apply(self, plugin_id: str, writes: Mapping[str, Any], *, at: datetime) -> None:
        """Apply a batch's store writes (``None`` deletes a key) as one change: the store as it
        will be afterwards must fit its limits (1,000 keys, 1 MiB, 256 KiB a value), whatever
        order the writes came in; otherwise nothing is written (:class:`PluginStoreFull`). Run
        it inside the writer transaction that keeps the batch."""

        if not writes:
            return
        sizes = self.store_sizes(plugin_id)
        documents: dict[str, str | None] = {}
        for key, value in writes.items():
            if value is None:
                sizes.pop(key, None)
                documents[key] = None
                continue
            document = store_document(value)
            size = len(document.encode("utf-8"))
            if size > STORE_VALUE_BYTES:
                raise PluginStoreFull("A stored value is at most 256 KiB.")
            sizes[key] = len(key.encode("utf-8")) + size
            documents[key] = document
        if len(sizes) > STORE_MAX_KEYS:
            raise PluginStoreFull("The plugin's store holds at most 1,000 keys.")
        if sum(sizes.values()) > STORE_TOTAL_BYTES:
            raise PluginStoreFull("The plugin's store holds at most 1 MiB.")
        for key, stored in documents.items():
            if stored is None:
                self._session.execute(
                    text("DELETE FROM plugin_store WHERE plugin_id = :plugin_id AND key = :key"),
                    {"plugin_id": plugin_id, "key": key},
                )
            else:
                self._session.execute(
                    text(
                        "INSERT INTO plugin_store (plugin_id, key, value_json, updated_at) "
                        "VALUES (:plugin_id, :key, :value, :at) ON CONFLICT(plugin_id, key) "
                        "DO UPDATE SET value_json = excluded.value_json, "
                        "updated_at = excluded.updated_at"
                    ),
                    {"plugin_id": plugin_id, "key": key, "value": stored, "at": stored_time(at)},
                )

    # -- a source's evidence (phase 5, part 2) ---------------------------------------------

    def replace_evidence(
        self,
        plugin: InstalledPlugin,
        *,
        run_id: str,
        contribution: str,
        inventory_record_id: int,
        items: Sequence[StoredEvidence],
        at: datetime,
    ) -> int:
        """Keep ``items`` as the plugin's newest evidence for one track: the earlier rows of the
        same plugin and contribution for the track are replaced. Run it inside the writer
        transaction that keeps the batch. Returns how many rows it stored."""

        self._session.execute(
            text(
                "DELETE FROM plugin_evidence WHERE inventory_record_id = :inventory "
                "AND plugin_id = :plugin_id AND contribution = :contribution"
            ),
            {
                "inventory": inventory_record_id,
                "plugin_id": plugin.id,
                "contribution": contribution,
            },
        )
        for item in items:
            self._session.execute(
                text(
                    "INSERT INTO plugin_evidence (inventory_record_id, plugin_id, plugin_version, "
                    "package_sha256, run_id, contribution, field, supports, weight, summary, "
                    "source_url, recorded_at) VALUES (:inventory, :plugin_id, :version, "
                    ":package, :run_id, :contribution, :field, :supports, :weight, :summary, "
                    ":url, :at)"
                ),
                {
                    "inventory": inventory_record_id,
                    "plugin_id": plugin.id,
                    "version": plugin.version,
                    "package": plugin.package_sha256,
                    "run_id": run_id,
                    "contribution": contribution,
                    "field": item.field,
                    "supports": 1 if item.supports else 0,
                    "weight": float(item.weight),
                    "summary": item.summary,
                    "url": item.source_url,
                    "at": stored_time(at),
                },
            )
        return len(items)

    def evidence_for(self, inventory_record_id: int) -> list[StoredEvidence]:
        """The evidence enabled plugins' sources keep for one track: only the rows of each
        plugin's installed version and package, ordered by plugin, contribution and row."""

        rows = (
            self._session.execute(
                text(
                    "SELECT e.plugin_id, p.name, e.plugin_version, e.contribution, e.field, "
                    "e.supports, e.weight, e.summary, e.source_url, e.run_id, e.recorded_at "
                    "FROM plugin_evidence e JOIN plugins p ON p.id = e.plugin_id "
                    "WHERE e.inventory_record_id = :inventory AND p.state = 'enabled' "
                    "AND p.version = e.plugin_version AND p.package_sha256 = e.package_sha256 "
                    "ORDER BY e.plugin_id, e.contribution, e.id"
                ),
                {"inventory": inventory_record_id},
            )
            .mappings()
            .all()
        )
        return [
            StoredEvidence(
                field=str(row["field"]),
                supports=bool(row["supports"]),
                weight=float(row["weight"]),
                summary=str(row["summary"]),
                source_url=None if row["source_url"] is None else str(row["source_url"]),
                plugin_id=str(row["plugin_id"]),
                plugin_name=str(row["name"]),
                plugin_version=str(row["plugin_version"]),
                contribution=str(row["contribution"]),
                run_id=str(row["run_id"]),
                recorded_at=_read_time(row["recorded_at"]),
            )
            for row in rows
        ]

    def evidence_in_run(self, run_id: str) -> int:
        return int(
            self._session.execute(
                text("SELECT COUNT(*) FROM plugin_evidence WHERE run_id = :run_id"),
                {"run_id": run_id},
            ).scalar_one()
        )

    # -- a dispatched run's batch receipts (T0994) ------------------------------------------

    def record_batch(
        self,
        run_id: str,
        batch: int,
        *,
        plugin_id: str,
        outputs_end: int,
        receipt: Mapping[str, Any],
        at: datetime,
    ) -> None:
        """Record that batch ``batch`` of the run finished, inside the transaction that keeps
        everything it sent. A second receipt for the same batch is refused by the primary key,
        so its whole transaction, and anything it would keep again, rolls back."""

        self._session.execute(
            text(
                "INSERT INTO plugin_run_batches (run_id, batch, plugin_id, outputs_end, "
                "receipt_json, recorded_at) VALUES (:run_id, :batch, :plugin_id, :end, "
                ":receipt, :at)"
            ),
            {
                "run_id": run_id,
                "batch": batch,
                "plugin_id": plugin_id,
                "end": outputs_end,
                "receipt": _json(dict(receipt)),
                "at": stored_time(at),
            },
        )

    def batch_receipts(self, run_id: str, *, after: int = -1) -> list[BatchReceipt]:
        """The run's receipts from batch ``after + 1`` on, in batch order."""

        rows = self._session.execute(
            text(
                "SELECT batch, outputs_end, receipt_json FROM plugin_run_batches "
                "WHERE run_id = :run_id AND batch > :after ORDER BY batch"
            ),
            {"run_id": run_id, "after": after},
        ).all()
        return [
            BatchReceipt(int(batch), int(end), json.loads(str(document)))
            for batch, end, document in rows
        ]

    def committed_outputs_end(self, run_id: str) -> int:
        """How far the run's outputs are committed (its latest receipt's end; 0: none)."""

        value = self._session.execute(
            text(
                "SELECT outputs_end FROM plugin_run_batches WHERE run_id = :run_id "
                "ORDER BY batch DESC LIMIT 1"
            ),
            {"run_id": run_id},
        ).scalar_one_or_none()
        return 0 if value is None else int(value)

    def waiting_candidates(self, plugin_id: str) -> list[tuple[str, int]]:
        """The plugin's proposals still waiting in Review: (candidate id, inventory id)."""

        rows = self._session.execute(
            text(
                "SELECT c.id, c.inventory_record_id FROM identification_candidates c "
                "JOIN inventory_records i ON i.id = c.inventory_record_id "
                "WHERE c.provider = :provider AND c.status = 'proposed' "
                "AND ((i.current_identification_run_id IS NULL "
                "AND c.identification_run_id IS NULL) "
                "OR c.identification_run_id = i.current_identification_run_id) "
                "ORDER BY c.inventory_record_id, c.id"
            ),
            {"provider": plugin_provider(plugin_id)},
        ).all()
        return [(str(candidate), int(inventory)) for candidate, inventory in rows]


def store_document(value: Any) -> str:
    """A store value as the store keeps it (compact JSON; its size is what the limits count)."""

    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _plugin(row: RowMapping) -> InstalledPlugin:
    reviewed = row["reviewed_json"]
    return InstalledPlugin(
        id=str(row["id"]),
        name=str(row["name"]),
        version=str(row["version"]),
        origin=row["origin"],
        state=row["state"],
        state_reason=row["state_reason"],
        approval=row["approval"],
        package_sha256=str(row["package_sha256"]),
        author_key_id=row["author_key_id"],
        install_path=row["install_path"],
        manifest=json.loads(str(row["manifest_json"])),
        grants=json.loads(str(row["grants_json"])),
        limits=json.loads(str(row["limits_json"])),
        reviewed=None if reviewed is None else json.loads(str(reviewed)),
        files_sha256=row["files_sha256"],
        revision=int(row["revision"]),
        installed_at=_read_time(row["installed_at"]),
        updated_at=_read_time(row["updated_at"]),
    )


__all__ = [
    "CONFIRMATION_SECONDS",
    "JOURNAL_EVENTS",
    "STORE_MAX_KEYS",
    "STORE_TOTAL_BYTES",
    "STORE_VALUE_BYTES",
    "Approval",
    "BatchReceipt",
    "ConfirmationOperation",
    "InstalledPlugin",
    "JournalEntry",
    "JournalOrigin",
    "PluginConfirmationRefused",
    "PluginOrigin",
    "PluginRecordChanged",
    "PluginRepository",
    "PluginState",
    "PluginStoreFull",
    "ProposalOrigin",
    "StoredEvidence",
    "store_document",
    "stored_time",
]
