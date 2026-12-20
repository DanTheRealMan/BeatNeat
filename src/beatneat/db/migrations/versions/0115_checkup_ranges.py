"""Track changed inventory and fingerprint ranges for the Library check-up.

Revision ID: 0115_checkup_ranges
Revises: 0114_plex_music_nfo

Ranges contain small groups of indexed IDs. Changes leave one dirty record per
affected range and advance the check's version in the same transaction. Root
edits also invalidate the entire cover scope. The tables only hold derived
counts and integer IDs. They are never used as write or Undo authority.
"""

from __future__ import annotations

from alembic import op

revision = "0115_checkup_ranges"
down_revision = "0114_plex_music_nfo"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False

_RANGE_BITS = 10
_CHECKS = ("look_alikes", "integrity", "genres", "cover_facts")
_TABLE_EVENTS = {
    "inventory_records": ("insert", "update", "delete"),
    "cover_facts": ("insert", "update", "delete"),
    "scan_roots": ("insert", "update", "delete"),
    "fingerprints": ("update", "delete"),
}
_INVENTORY_FIELDS = (
    "id",
    "status",
    "fingerprint_state",
    "current_fingerprint_id",
    "audio_integrity_state",
    "genre",
    "metadata_state",
    "normalized_path",
    "filename",
    "size_bytes",
    "modified_time_ns",
)
_COVER_FIELDS = ("id", "status", "normalized_path", "filename", "size_bytes", "modified_time_ns")
_FACT_FIELDS = (
    "inventory_record_id",
    "size_bytes",
    "modified_time_ns",
    "facts_version",
    "stale_at",
)
_FINGERPRINT_FIELDS = ("id", "algorithm", "algorithm_version")


def _changed(fields: tuple[str, ...]) -> str:
    return " OR ".join(f"OLD.{field} IS NOT NEW.{field}" for field in fields)


def _signal(tool: str, condition: str, *, scope: bool = False) -> str:
    column = ", scope_generation = scope_generation + 1" if scope else ""
    return (
        "UPDATE library_checkup_generations SET generation = generation + 1"  # nosec B608
        f"{column} WHERE tool = '{tool}' AND ({condition});"
    )


def _touch(tool: str, identities: tuple[str, ...], condition: str) -> str:
    # All names and predicates come from fixed literals in this revision.
    def branch(identity: str) -> str:
        return (
            f"SELECT '{tool}', {identity} >> {_RANGE_BITS} "  # nosec B608
            f"WHERE {identity} IS NOT NULL AND ({condition})"
        )

    query = " UNION ".join(map(branch, identities))
    return (
        "INSERT INTO library_checkup_ranges (tool, partition) "  # nosec B608
        f"{query} ON CONFLICT(tool, partition) DO UPDATE SET dirty = 1 WHERE dirty = 0;"
    )


def _step(tool: str, ids: tuple[str, ...], condition: str) -> str:
    return f"{_touch(tool, ids, condition)}\n{_signal(tool, condition)}"


def _eligibility(row: str, tool: str) -> str:
    available = f"{row}.status != 'unavailable'"
    if tool == "integrity":
        return f"{available} AND {row}.audio_integrity_state IN ('attention', 'fail')"
    if tool == "genres":
        return (
            f"{available} AND {row}.metadata_state = 'read' "
            f"AND NULLIF(TRIM({row}.genre), '') IS NULL"
        )
    if tool == "look_alikes":
        return (
            f"CASE WHEN {available} AND {row}.fingerprint_state = 'ready' "
            f"THEN {row}.current_fingerprint_id END"
        )
    return f"{row}.status NOT IN ('unavailable', 'error') AND {row}.filename NOT LIKE '.%'"


def _inventory_steps(event: str) -> str:
    rows = {"insert": ("NEW",), "update": ("OLD", "NEW"), "delete": ("OLD",)}[event]
    steps: list[str] = []
    for tool in _CHECKS:
        old = _eligibility("OLD", tool)
        new = _eligibility("NEW", tool)
        if tool == "look_alikes":
            if event == "update":
                condition = f"({old}) IS NOT ({new})"
            else:
                condition = f"({_eligibility(rows[0], tool)}) IS NOT NULL"
            steps.append(
                _step(tool, tuple(f"({_eligibility(row, tool)})" for row in rows), condition)
            )
            continue
        if event != "update":
            condition = _eligibility(rows[0], tool)
        elif tool == "cover_facts":
            condition = f"(({old}) OR ({new})) AND ({_changed(_COVER_FIELDS)})"
        else:
            condition = f"(({old}) IS NOT ({new})) OR (OLD.id IS NOT NEW.id AND ({old}))"
        steps.append(_step(tool, tuple(f"{row}.id" for row in rows), condition))
    return "\n".join(steps)


def _create(table: str, event: str, body: str, fields: tuple[str, ...] = ()) -> None:
    columns = f" OF {', '.join(fields)}" if fields else ""
    op.execute(
        f"CREATE TRIGGER trg_checkup_{table}_{event} AFTER {event.upper()}{columns} "  # nosec B608
        f"ON {table} BEGIN\n{body}\nEND"
    )


def upgrade() -> None:
    names = ", ".join(f"'{check}'" for check in _CHECKS)
    op.execute(
        "CREATE TABLE library_checkup_generations ("
        f" tool TEXT PRIMARY KEY CHECK (tool IN ({names})),"
        " generation INTEGER NOT NULL DEFAULT 0 CHECK (generation >= 0),"
        " scope_generation INTEGER NOT NULL DEFAULT 0 CHECK (scope_generation >= 0)"
        ") WITHOUT ROWID"
    )
    rows = ", ".join(f"('{check}')" for check in _CHECKS)
    op.execute(f"INSERT INTO library_checkup_generations (tool) VALUES {rows}")  # nosec B608
    op.execute(
        "CREATE TABLE library_checkup_ranges ("
        f" tool TEXT NOT NULL CHECK (tool IN ({names})),"
        " partition INTEGER NOT NULL,"
        " found INTEGER NOT NULL DEFAULT 0 CHECK (found >= 0),"
        " dirty INTEGER NOT NULL DEFAULT 1 CHECK (dirty IN (0, 1)),"
        " PRIMARY KEY (tool, partition)"
        ") WITHOUT ROWID"
    )
    op.execute(
        "CREATE INDEX ix_checkup_dirty_ranges ON library_checkup_ranges (tool, partition) "
        "WHERE dirty = 1"
    )

    for event, row in (("insert", "NEW"), ("update", "OLD"), ("delete", "OLD")):
        _create(
            "inventory_records",
            event,
            _inventory_steps(event),
            _INVENTORY_FIELDS if event == "update" else (),
        )
        _create(
            "cover_facts",
            event,
            _step(
                "cover_facts",
                ("OLD.inventory_record_id", "NEW.inventory_record_id")
                if event == "update"
                else (f"{row}.inventory_record_id",),
                _changed(_FACT_FIELDS) if event == "update" else "1",
            ),
            _FACT_FIELDS if event == "update" else (),
        )
        _create(
            "scan_roots",
            event,
            _signal(
                "cover_facts",
                _changed(("path", "recursive")) if event == "update" else "1",
                scope=True,
            ),
            ("path", "recursive") if event == "update" else (),
        )
    _create(
        "fingerprints",
        "update",
        _step("look_alikes", ("OLD.id", "NEW.id"), _changed(_FINGERPRINT_FIELDS)),
        _FINGERPRINT_FIELDS,
    )
    _create("fingerprints", "delete", _step("look_alikes", ("OLD.id",), "1"))


def downgrade() -> None:
    for table, events in _TABLE_EVENTS.items():
        for event in events:
            op.execute(f"DROP TRIGGER trg_checkup_{table}_{event}")
    entries = ", ".join(f"'library-checkup-v1-{check}'" for check in _CHECKS)
    op.execute(f"DELETE FROM app_settings WHERE key IN ({entries})")  # nosec B608
    op.execute("DROP TABLE library_checkup_ranges")
    op.execute("DROP TABLE library_checkup_generations")
