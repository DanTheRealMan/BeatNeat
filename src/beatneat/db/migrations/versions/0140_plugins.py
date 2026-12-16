"""Installed plugins, their append-only journal, their proposals' origins and their stores.

Plugins that propose (0.8.62; phase 1, the guards, phase 2, the WebAssembly host, and the
review's hardening; one revision while the release is built). 0.8.62 composed it after its
0137_review_queue_indexes (it was built on 0.8.61's 0135; its number stayed 0140, only
``down_revision`` changed). Seven tables:

* ``plugins``: one row per plugin id installed on this computer: its name, version, origin
  (reviewed or in development), state, approval policy, the package's SHA-256 and author key,
  the SHA-256 of its signed file list (``files_sha256``, checked again on Enable), the manifest,
  the grants, its own limits and its ``revision``, which every change to the row raises (a
  confirmation names the revision it was given for). Removing a plugin keeps its row (state
  ``removed``) so its history stays readable.
* ``plugin_confirmations``: every confirmation a preview gave (install, update, permissions,
  removal): the plugin, the digest of exactly what the preview showed, the plugin's revision
  then, when it expires and when it was used. It is single-use: a used row never changes
  again, and the execute checks it inside its own write transaction.
* ``plugin_journal``: every install, update, enable, disable, grant, revoke, removal,
  withdrawal, refused proposal, refused request, failed batch and rate limit, append-only (no
  update, no delete).
* ``plugin_candidate_origins``: for each Review candidate a plugin proposed, the plugin, its
  version and package, the run and the contribution, append-only. The candidate itself is an
  ordinary ``identification_candidates`` row with the provider ``plugin:<id>``; this table
  names no foreign key, so research retention can still remove old candidates.
* ``plugin_store``: each plugin's own small key-value store (at most 1 MiB in all, kept by the
  host; a plugin has no writable folder). It changes freely and is not history.
* ``plugin_evidence``: the evidence a plugin's source sent for a track in a run (phase 5, part
  2): the field, whether it supports, its weight, its summary and an optional link on a granted
  host. A later batch of the same plugin and contribution replaces a track's rows, so it holds
  the newest. Deep Research reads it for the track's proposals (labelled with the plugin,
  never a kind of evidence) while Plugin evidence in Deep Research is on.
* ``plugin_run_batches``: one receipt per finished batch of a dispatched plugin run (and one for
  its finish), written in the same transaction as everything the batch keeps (its proposals,
  evidence, store and journal): how far the run's ``outputs.jsonl`` holds it and its counts.
  Continue reads the receipts before it starts the plugin, so a batch whose commit landed is
  never sent again, whatever the run's saved place says. Append-only.

Plain SQL only (SQLite 3.37.2); every CHECK uses built-in functions. A downgrade is refused once
any of the six history and state tables holds a row: it would discard the plugins' audit trail,
their evidence, their runs' receipts or their stored values (confirmations are short-lived and
go with the tables).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.engine import Connection

revision = "0140_plugins"
down_revision = "0137_review_queue_indexes"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False

_PLUGINS = "plugins"
_JOURNAL = "plugin_journal"
_ORIGINS = "plugin_candidate_origins"
_STORE = "plugin_store"
_CONFIRMATIONS = "plugin_confirmations"
_EVIDENCE = "plugin_evidence"
_BATCHES = "plugin_run_batches"

# A plugin id: lower case words joined by single hyphens, 1 to 48 characters.
_ID = (
    "typeof({column}) = 'text' AND length({column}) BETWEEN 1 AND 48 "
    "AND {column} GLOB '[a-z]*' AND {column} NOT GLOB '*[^a-z0-9-]*' "
    "AND {column} NOT GLOB '*--*' AND {column} NOT GLOB '*-'"
)
_VERSION = (
    "typeof({column}) = 'text' AND length({column}) BETWEEN 5 AND 16 "
    "AND {column} GLOB '[0-9]*.[0-9]*.[0-9]*' AND {column} NOT GLOB '*[^0-9.]*'"
)
_SHA256 = (
    "typeof({column}) = 'text' AND length(CAST({column} AS BLOB)) = 64 "
    "AND {column} NOT GLOB '*[^0-9a-f]*'"
)
_EVENTS = (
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
)


def _object(column: str, limit: int) -> str:
    return (
        f"typeof({column}) = 'text' AND length({column}) BETWEEN 2 AND {limit} "
        f"AND json_valid({column}) AND json_type({column}) = 'object'"
    )


def upgrade() -> None:
    op.create_table(
        _PLUGINS,
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("version", sa.Text(), nullable=False),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("state_reason", sa.Text()),
        sa.Column("approval", sa.Text(), nullable=False),
        sa.Column("package_sha256", sa.Text(), nullable=False),
        sa.Column("author_key_id", sa.Text()),
        sa.Column("install_path", sa.Text()),
        sa.Column("manifest_json", sa.Text(), nullable=False),
        sa.Column("grants_json", sa.Text(), nullable=False),
        sa.Column("limits_json", sa.Text(), nullable=False),
        sa.Column("reviewed_json", sa.Text()),
        sa.Column("files_sha256", sa.Text()),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("installed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            _ID.format(column="id")
            + " AND typeof(name) = 'text' AND length(name) BETWEEN 1 AND 64 "
            + "AND instr(name, char(0)) = 0 AND "
            + _VERSION.format(column="version"),
            name="ck_plugins_identity",
        ),
        sa.CheckConstraint(
            "origin IN ('reviewed', 'development') "
            "AND state IN ('enabled', 'disabled', 'needs_update', 'revoked', 'removed') "
            "AND approval IN ('one_at_a_time', 'also_in_bulk') "
            "AND (state_reason IS NULL OR (typeof(state_reason) = 'text' "
            "AND length(state_reason) BETWEEN 1 AND 500))",
            name="ck_plugins_state",
        ),
        sa.CheckConstraint(
            _SHA256.format(column="package_sha256")
            + " AND (author_key_id IS NULL OR (typeof(author_key_id) = 'text' "
            "AND length(CAST(author_key_id AS BLOB)) = 32 "
            "AND author_key_id NOT GLOB '*[^0-9a-f]*')) "
            "AND (install_path IS NULL OR (typeof(install_path) = 'text' "
            "AND length(install_path) BETWEEN 1 AND 1024 AND instr(install_path, char(0)) = 0)) "
            "AND (files_sha256 IS NULL OR ("
            + _SHA256.format(column="files_sha256")
            + ")) AND typeof(revision) = 'integer' AND revision >= 1",
            name="ck_plugins_package",
        ),
        sa.CheckConstraint(
            _object("manifest_json", 65536)
            + " AND "
            + _object("grants_json", 16384)
            + " AND "
            + _object("limits_json", 4096)
            + " AND (reviewed_json IS NULL OR ("
            + _object("reviewed_json", 65536)
            + "))",
            name="ck_plugins_documents",
        ),
    )
    op.create_table(
        _JOURNAL,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("plugin_id", sa.Text(), nullable=False),
        sa.Column("plugin_version", sa.Text(), nullable=False),
        sa.Column("event", sa.Text(), nullable=False),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("confirmation_id", sa.Text()),
        sa.Column("details_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            _ID.format(column="plugin_id") + " AND " + _VERSION.format(column="plugin_version"),
            name="ck_plugin_journal_plugin",
        ),
        sa.CheckConstraint(
            "event IN (" + ", ".join(f"'{event}'" for event in _EVENTS) + ") "
            "AND origin IN ('desktop', 'automation', 'host') "
            "AND (confirmation_id IS NULL OR ("
            + _SHA256.format(column="confirmation_id")
            + ")) AND "
            + _object("details_json", 16384),
            name="ck_plugin_journal_event",
        ),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_plugin_journal_plugin", _JOURNAL, ["plugin_id", "id"])
    op.create_table(
        _ORIGINS,
        sa.Column("candidate_id", sa.Text(), primary_key=True),
        sa.Column("inventory_record_id", sa.Integer(), nullable=False),
        sa.Column("plugin_id", sa.Text(), nullable=False),
        sa.Column("plugin_version", sa.Text(), nullable=False),
        sa.Column("package_sha256", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("contribution", sa.Text(), nullable=False),
        sa.Column("fields_json", sa.Text(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "typeof(candidate_id) = 'text' AND length(candidate_id) BETWEEN 1 AND 36 "
            "AND typeof(inventory_record_id) = 'integer' AND inventory_record_id > 0 AND "
            + _ID.format(column="plugin_id")
            + " AND "
            + _VERSION.format(column="plugin_version")
            + " AND "
            + _SHA256.format(column="package_sha256"),
            name="ck_plugin_origin_plugin",
        ),
        sa.CheckConstraint(
            "typeof(run_id) = 'text' AND length(run_id) BETWEEN 1 AND 64 "
            "AND run_id NOT GLOB '*[^0-9A-Za-z_-]*' "
            "AND typeof(contribution) = 'text' AND length(contribution) BETWEEN 1 AND 48 "
            "AND contribution NOT GLOB '*[^a-z0-9-]*' "
            "AND typeof(fields_json) = 'text' AND length(fields_json) BETWEEN 2 AND 512 "
            "AND json_valid(fields_json) AND json_type(fields_json) = 'array'",
            name="ck_plugin_origin_run",
        ),
    )
    op.create_index("ix_plugin_origins_plugin_time", _ORIGINS, ["plugin_id", "recorded_at"])
    op.create_index("ix_plugin_origins_run", _ORIGINS, ["run_id"])
    op.create_index("ix_plugin_origins_inventory", _ORIGINS, ["inventory_record_id"])
    op.create_table(
        _STORE,
        sa.Column("plugin_id", sa.Text(), primary_key=True),
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("value_json", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            _ID.format(column="plugin_id")
            + " AND typeof(key) = 'text' AND length(key) BETWEEN 1 AND 128 "
            "AND key NOT GLOB '*[^A-Za-z0-9._:-]*' "
            "AND typeof(value_json) = 'text' AND length(value_json) BETWEEN 1 AND 262144 "
            "AND json_valid(value_json)",
            name="ck_plugin_store_entry",
        ),
        sqlite_with_rowid=False,
    )
    op.create_table(
        _CONFIRMATIONS,
        sa.Column("confirmation_id", sa.Text(), primary_key=True),
        sa.Column("plugin_id", sa.Text(), nullable=False),
        sa.Column("operation", sa.Text(), nullable=False),
        sa.Column("binding_sha256", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            _SHA256.format(column="confirmation_id")
            + " AND "
            + _ID.format(column="plugin_id")
            + " AND operation IN ('install', 'update', 'permissions', 'remove') AND "
            + _SHA256.format(column="binding_sha256")
            + " AND typeof(revision) = 'integer' AND revision >= 0",
            name="ck_plugin_confirmation",
        ),
        sqlite_with_rowid=False,
    )
    op.create_index("ix_plugin_confirmations_plugin", _CONFIRMATIONS, ["plugin_id", "issued_at"])
    op.create_table(
        _EVIDENCE,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("inventory_record_id", sa.Integer(), nullable=False),
        sa.Column("plugin_id", sa.Text(), nullable=False),
        sa.Column("plugin_version", sa.Text(), nullable=False),
        sa.Column("package_sha256", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("contribution", sa.Text(), nullable=False),
        sa.Column("field", sa.Text(), nullable=False),
        sa.Column("supports", sa.Integer(), nullable=False),
        sa.Column("weight", sa.Float(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("source_url", sa.Text()),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "typeof(inventory_record_id) = 'integer' AND inventory_record_id > 0 AND "
            + _ID.format(column="plugin_id")
            + " AND "
            + _VERSION.format(column="plugin_version")
            + " AND "
            + _SHA256.format(column="package_sha256")
            + " AND typeof(run_id) = 'text' AND length(run_id) BETWEEN 1 AND 64 "
            "AND run_id NOT GLOB '*[^0-9A-Za-z_-]*' "
            "AND typeof(contribution) = 'text' AND length(contribution) BETWEEN 1 AND 48 "
            "AND contribution NOT GLOB '*[^a-z0-9-]*'",
            name="ck_plugin_evidence_origin",
        ),
        sa.CheckConstraint(
            "typeof(field) = 'text' AND length(field) BETWEEN 1 AND 32 "
            "AND field NOT GLOB '*[^a-z_]*' "
            "AND supports IN (0, 1) "
            "AND typeof(weight) IN ('real', 'integer') AND weight >= 0 AND weight <= 1 "
            "AND typeof(summary) = 'text' AND length(summary) BETWEEN 1 AND 300 "
            "AND instr(summary, char(0)) = 0 "
            "AND (source_url IS NULL OR (typeof(source_url) = 'text' "
            "AND length(source_url) BETWEEN 9 AND 2000 AND source_url GLOB 'https://*'))",
            name="ck_plugin_evidence_item",
        ),
        sqlite_autoincrement=True,
    )
    op.create_index(
        "ix_plugin_evidence_track", _EVIDENCE, ["inventory_record_id", "plugin_id", "contribution"]
    )
    op.create_index("ix_plugin_evidence_run", _EVIDENCE, ["run_id"])
    op.create_table(
        _BATCHES,
        sa.Column("run_id", sa.Text(), primary_key=True),
        sa.Column("batch", sa.Integer(), primary_key=True),
        sa.Column("plugin_id", sa.Text(), nullable=False),
        sa.Column("outputs_end", sa.Integer(), nullable=False),
        sa.Column("receipt_json", sa.Text(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "typeof(run_id) = 'text' AND length(run_id) BETWEEN 1 AND 64 "
            "AND run_id NOT GLOB '*[^0-9A-Za-z_-]*' "
            "AND typeof(batch) = 'integer' AND batch >= 0 AND "
            + _ID.format(column="plugin_id")
            + " AND typeof(outputs_end) = 'integer' AND outputs_end >= 0 AND "
            + _object("receipt_json", 65536),
            name="ck_plugin_run_batch",
        ),
        sqlite_with_rowid=False,
    )
    # A receipt is written once, with its batch's commit, and never changes.
    for event in ("UPDATE", "DELETE"):
        op.execute(
            f"CREATE TRIGGER trg_plugin_run_batch_no_{event.lower()} "
            f"BEFORE {event} ON {_BATCHES} "
            "FOR EACH ROW BEGIN SELECT RAISE(ABORT, 'a plugin batch receipt is written once'); END"
        )
    # Single-use: a row changes once, from unused to used, and nothing else about it changes.
    op.execute(
        "CREATE TRIGGER trg_plugin_confirmation_single_use BEFORE UPDATE ON plugin_confirmations "
        "FOR EACH ROW WHEN OLD.used_at IS NOT NULL OR NEW.used_at IS NULL "
        "OR NEW.confirmation_id IS NOT OLD.confirmation_id OR NEW.plugin_id IS NOT OLD.plugin_id "
        "OR NEW.operation IS NOT OLD.operation OR NEW.binding_sha256 IS NOT OLD.binding_sha256 "
        "OR NEW.revision IS NOT OLD.revision OR NEW.issued_at IS NOT OLD.issued_at "
        "OR NEW.expires_at IS NOT OLD.expires_at "
        "BEGIN SELECT RAISE(ABORT, 'a plugin confirmation is used once'); END"
    )
    for table, label, message in (
        (_JOURNAL, "journal", "the plugin journal is append-only"),
        (_ORIGINS, "origin", "plugin proposal origins are append-only"),
    ):
        for event in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER trg_plugin_{label}_no_{event.lower()} "
                f"BEFORE {event} ON {table} "
                f"FOR EACH ROW BEGIN SELECT RAISE(ABORT, '{message}'); END"
            )


def refuse_downgrade(bind: Connection) -> None:
    """Kept plugin data refuses the downgrade (checked before a downgrade's first step too)."""

    for table in (_JOURNAL, _PLUGINS, _ORIGINS, _STORE, _EVIDENCE, _BATCHES):
        rows = sa.select(sa.literal(1)).select_from(sa.table(table))
        if bind.scalar(sa.select(rows.exists())):
            raise RuntimeError("A downgrade would discard the plugins and their journal.")


def downgrade() -> None:
    refuse_downgrade(op.get_bind())
    op.drop_table(_BATCHES)
    op.drop_table(_EVIDENCE)
    op.drop_table(_CONFIRMATIONS)
    op.drop_table(_STORE)
    op.drop_table(_ORIGINS)
    op.drop_table(_JOURNAL)
    op.drop_table(_PLUGINS)
