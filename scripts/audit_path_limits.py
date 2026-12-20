"""Read-only audit: which files' write paths exceed a file-system limit, before and after 0.7.60.

Example: a valid 176-character, 190-byte target name made a staged copy name of
262 UTF-8 bytes, which the NAS (255 bytes per name) refused mid-batch. This audit measures, on an
inventory database opened read-only (``mode=ro`` and ``PRAGMA query_only``) and without touching
any media file, how many files are affected:

* ``inventory``: every inventoried file whose write would, under the pre-0.7.60 naming, create a
  name over 255 UTF-8 bytes (the in-place staged, Undo and rollback copies and a cover write's
  copies of its current name; the staged copy of the target the saved template renders; that
  rendered name itself under the old character-only cap), how many still would under the
  bounded 0.7.60 names (none is expected), and which files 0.7.60's write readiness refuses
  (``not_writable_path``, by role, with no full-path limit and with the 259-character one).
* ``journal``: the file Applies whose recorded staged name is over 255 bytes, by their latest
  event, and the bulk Applies the journal records as compensated after an ``OSError``, with the
  members they rolled back.

Usage: ``uv run python scripts/audit_path_limits.py --database <inventory.sqlite3>
--output <report.json>``.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath
from typing import Any
from unittest import mock

from beatneat.application.album_name_parts import NamedSong, own_album_parts
from beatneat.application.path_readiness import (
    filename_limits,
    planned_path_violations,
    settings_backup_root,
)
from beatneat.config import UserSettings
from beatneat.db.compressed_text import journal_document_sql, register_sql_function
from beatneat.domain import naming
from beatneat.domain.metadata import normalize_position
from beatneat.domain.naming import (
    NamingError,
    NamingMetadata,
    place_rendered_mp3_path,
    render_relative_media_path,
)
from beatneat.domain.path_limits import (
    MAX_NAME_UTF8_BYTES,
    WINDOWS_MAX_PATH,
    bounded_marked_name,
    bounded_operation_name,
    legacy_operation_name,
    utf8_length,
)

_MANIFEST = "0" * 64
_DOCUMENT = journal_document_sql()
_OPERATION = "0" * 32
_SETTINGS_KEY = "user-settings-v1"


def connect_read_only(database: Path) -> sqlite3.Connection:
    """The database opened read-only: ``mode=ro`` and ``PRAGMA query_only``."""

    connection = sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True, timeout=30)
    connection.execute("PRAGMA query_only=ON")
    # 0.8.x (unreleased; part Z): compressed journal payloads are read through this function.
    register_sql_function(connection)
    return connection


def saved_settings(connection: sqlite3.Connection) -> UserSettings:
    row = connection.execute(
        "SELECT value FROM app_settings WHERE key = ?", (_SETTINGS_KEY,)
    ).fetchone()
    if row is None:
        return UserSettings()
    document = json.loads(row[0])
    known = {key: value for key, value in document.items() if key in UserSettings.model_fields}
    return UserSettings.model_validate(known)


def legacy_names(name: str) -> dict[str, str]:
    """The names a pre-0.7.60 write derived from a file named ``name`` (in place)."""

    stem, suffix = _split(name)
    return {
        "staged_copy": legacy_operation_name(
            stem=stem, token=_MANIFEST, marker="stage", suffix=suffix
        ),
        "undo_staged_copy": legacy_operation_name(
            stem=stem, token=_OPERATION, marker="undo-stage", suffix=suffix
        ),
        "rollback_copy": f".{name}.rollback",
        "cover_staged_copy": f".{name}.{_OPERATION}.stage",
        "cover_undo_staged_copy": f".{name}.{_OPERATION}.undo.stage",
    }


def bounded_names(name: str, parent: PureWindowsPath) -> dict[str, str]:
    """The same names as 0.7.60 bounds them beside ``parent``."""

    stem, suffix = _split(name)
    return {
        "staged_copy": bounded_operation_name(
            stem=stem, token=_MANIFEST, marker="stage", suffix=suffix, parent=parent
        ),
        "undo_staged_copy": bounded_operation_name(
            stem=stem, token=_OPERATION, marker="undo-stage", suffix=suffix, parent=parent
        ),
        "rollback_copy": bounded_marked_name(name=name, marker="rollback", parent=parent),
        "cover_staged_copy": bounded_operation_name(
            stem=name, token=_OPERATION, marker="stage", parent=parent
        ),
        "cover_undo_staged_copy": bounded_operation_name(
            stem=name, token=_OPERATION, marker="undo.stage", parent=parent
        ),
    }


@contextmanager
def character_only_renderer() -> Iterator[None]:
    """The renderer as it was before 0.7.60: names capped in characters only."""

    with (
        mock.patch.object(naming, "utf8_length", lambda _text: 0),
        mock.patch.object(naming, "name_within_limits", lambda _name: True),
    ):
        yield


def audit_inventory(
    connection: sqlite3.Connection, settings: UserSettings, *, roots: Sequence[Path] = ()
) -> dict[str, Any]:
    """The inventory part of the report (see the module)."""

    # Resolved as every write resolves it (a mapped drive becomes its UNC path, which is longer).
    from beatneat.application.recovery_root_names import RecoveryRootName

    backup_root = settings_backup_root(settings) or Path("C:\\") / RecoveryRootName.LEGACY
    counts: Counter[str] = Counter()
    refused_roles: Counter[str] = Counter()
    refused_roles_max_path: Counter[str] = Counter()
    examples: dict[str, list[str]] = {}

    def example(key: str, value: str) -> None:
        bucket = examples.setdefault(key, [])
        if len(bucket) < 5:
            bucket.append(value)

    rows = connection.execute(
        "SELECT path, title, artist, album_artist, album, track_number, track_total, "
        "disc_number, disc_total, coalesce(date, year), genre FROM inventory_records"
    )
    for row in rows:
        path = Path(row[0])
        counts["files"] += 1
        parent = PureWindowsPath(str(path.parent))
        if utf8_length(path.name) > MAX_NAME_UTF8_BYTES:
            counts["current_name_over_255_bytes"] += 1
        legacy_over = [
            role
            for role, value in legacy_names(path.name).items()
            if utf8_length(value) > MAX_NAME_UTF8_BYTES
        ]
        if legacy_over:
            counts["in_place_legacy_over_255_bytes"] += 1
            for role in legacy_over:
                counts[f"in_place_legacy_over_255_bytes:{role}"] += 1
            example("in_place_legacy_over_255_bytes", str(path))
        if any(
            utf8_length(value) > MAX_NAME_UTF8_BYTES
            for value in bounded_names(path.name, parent).values()
        ):
            counts["in_place_bounded_over_255_bytes"] += 1
        root = _root_of(path, roots)
        target = _rendered_target(path, root, row, settings) if root is not None else None
        if target is not None:
            counts["rendered"] += 1
            if target != path:
                counts["rendered_renamed"] += 1
            stem, suffix = _split(target.name)
            legacy_stage = legacy_operation_name(
                stem=stem, token=_MANIFEST, marker="stage", suffix=suffix
            )
            if utf8_length(legacy_stage) > MAX_NAME_UTF8_BYTES:
                counts["rendered_target_legacy_staged_over_255_bytes"] += 1
                example("rendered_target_legacy_staged_over_255_bytes", str(target))
            old = _rendered_target(path, root, row, settings, character_only=True)
            if old is not None and utf8_length(old.name) > MAX_NAME_UTF8_BYTES:
                counts["rendered_name_over_255_bytes_before_0760"] += 1
                example("rendered_name_over_255_bytes_before_0760", str(old))
        effective = target or path
        for max_path, bucket in ((None, refused_roles), (WINDOWS_MAX_PATH, refused_roles_max_path)):
            violations = planned_path_violations(
                source=path,
                target=effective,
                backup_root=backup_root,
                max_path=max_path,
                exists=lambda _folder: True,
            )
            if violations:
                bucket["files"] += 1
                for role in {item.role for item in violations}:
                    bucket[role] += 1
                if max_path is None:
                    example("refused_without_path_limit", str(path))
    return {
        "counts": dict(sorted(counts.items())),
        "write_readiness_refusals": dict(sorted(refused_roles.items())),
        "write_readiness_refusals_with_max_path_259": dict(sorted(refused_roles_max_path.items())),
        "examples": examples,
        "settings": {
            "naming_template": settings.naming_template,
            "path_update_mode": settings.path_update_mode,
            "backup_directory": str(backup_root),
        },
    }


def audit_journal(connection: sqlite3.Connection) -> dict[str, Any]:
    """The journal part of the report (see the module)."""

    latest: dict[str, str] = {}
    staged_names: dict[str, str] = {}
    for operation_id, event_type, staged in connection.execute(
        f"SELECT operation_id, event_type, json_extract({_DOCUMENT}, '$.staged') "  # nosec B608 # fixed column expression
        "FROM file_transaction_events WHERE transaction_kind = 'file_apply' ORDER BY sequence"
    ):
        latest[operation_id] = event_type
        if isinstance(staged, str):
            staged_names[operation_id] = PureWindowsPath(staged).name
    over = {
        operation_id: name
        for operation_id, name in staged_names.items()
        if utf8_length(name) > MAX_NAME_UTF8_BYTES
    }
    by_state = Counter(latest[operation_id] for operation_id in over)
    compensations: list[dict[str, Any]] = []
    for operation_id, occurred_at, document in connection.execute(
        "SELECT operation_id, occurred_at, payload_document FROM bulk_file_transaction_events "
        "WHERE event_type = 'COMPENSATION_INTENT' ORDER BY sequence"
    ):
        payload = json.loads(document)
        compensations.append(
            {
                "bulk_operation_id": operation_id,
                "occurred_at": occurred_at,
                "error_kind": payload.get("error_kind"),
                "completed_members": payload.get("completed_members"),
                "member_count": payload.get("member_count"),
            }
        )
    os_errors = [item for item in compensations if item["error_kind"] == "OSError"]
    failed_members = _failed_members(connection, {item["bulk_operation_id"] for item in os_errors})
    return {
        "file_applies": len(latest),
        "staged_name_over_255_bytes": len(over),
        "staged_name_over_255_bytes_by_latest_event": dict(sorted(by_state.items())),
        "staged_name_over_255_bytes_operations": sorted(over),
        "bulk_compensations": len(compensations),
        "bulk_compensations_by_error_kind": dict(
            sorted(Counter(str(item["error_kind"]) for item in compensations).items())
        ),
        "bulk_os_error_compensations": os_errors,
        "bulk_os_error_members_rolled_back": sum(
            int(item["completed_members"] or 0) for item in os_errors
        ),
        "bulk_os_error_failed_members": failed_members,
        "bulk_os_error_failed_members_with_over_long_staged_name": sum(
            1 for item in failed_members if item["staged_name_utf8_bytes"] > MAX_NAME_UTF8_BYTES
        ),
    }


def _failed_members(
    connection: sqlite3.Connection, bulk_operation_ids: set[str]
) -> list[dict[str, Any]]:
    """Each OS-error batch's failed member: the member after the committed ones."""

    found: list[dict[str, Any]] = []
    for bulk_operation_id in sorted(bulk_operation_ids):
        row = connection.execute(
            "SELECT payload_document FROM bulk_file_transaction_events "
            "WHERE operation_id = ? AND event_type = 'COMPENSATION_INTENT'",
            (bulk_operation_id,),
        ).fetchone()
        payload = json.loads(row[0])
        members = payload.get("member_operation_ids") or []
        index = int(payload.get("completed_members") or 0)
        if index >= len(members):
            continue
        member = members[index]
        staged = connection.execute(
            f"SELECT json_extract({_DOCUMENT}, '$.staged'), "  # nosec B608 # fixed column expression
            f"json_extract({_DOCUMENT}, '$.source') FROM file_transaction_events "
            "WHERE operation_id = ? ORDER BY event_index LIMIT 1",
            (member,),
        ).fetchone()
        if staged is None or not isinstance(staged[0], str):
            continue
        name = PureWindowsPath(staged[0]).name
        last = connection.execute(
            "SELECT event_type FROM file_transaction_events WHERE operation_id = ? "
            "ORDER BY event_index DESC LIMIT 1",
            (member,),
        ).fetchone()
        found.append(
            {
                "bulk_operation_id": bulk_operation_id,
                "member_operation_id": member,
                "source": staged[1],
                "staged_name_utf8_bytes": utf8_length(name),
                "staged_name_characters": len(name),
                "latest_event": None if last is None else last[0],
            }
        )
    return found


def _rendered_target(
    path: Path,
    root: Path,
    row: Sequence[Any],
    settings: UserSettings,
    *,
    character_only: bool = False,
) -> Path | None:
    if settings.path_update_mode == "keep_current":
        return path
    track, track_total = normalize_position(row[5], row[6])
    disc, disc_total = normalize_position(row[7], row[8])
    try:
        metadata = NamingMetadata(
            album_artist=_text(row[3]) or _text(row[2]),
            album=_text(row[4]),
            title=_text(row[1]),
            disc_number=disc,
            disc_total=disc_total,
            track_number=track,
            track_total=track_total,
            artist=_text(row[2]),
        )
        limits = filename_limits(settings, root)
        # The album's year and genre from the row itself: only the length matters here.
        metadata = own_album_parts(
            NamedSong(path, metadata, row[9], _text(row[10])),
            template=settings.naming_template,
            library_root=root,
            limits=limits,
        )
        with character_only_renderer() if character_only else _nothing():
            rendered = render_relative_media_path(
                settings.naming_template,
                metadata,
                source_suffix=path.suffix,
                include_disc_when_single=settings.include_disc_when_single,
                limits=limits,
            )
            placed = place_rendered_mp3_path(
                current_relative_path=PureWindowsPath(*path.relative_to(root).parts),
                rendered_path=rendered,
                limits=limits,
            )
    except (NamingError, TypeError, ValueError):
        return None
    return root.joinpath(*placed.parts)


@contextmanager
def _nothing() -> Iterator[None]:
    yield


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _root_of(path: Path, roots: Sequence[Path]) -> Path | None:
    containing = [root for root in roots if path.is_relative_to(root)]
    return max(containing, key=lambda root: len(root.parts)) if containing else None


def _split(name: str) -> tuple[str, str]:
    pure = PureWindowsPath(name)
    return pure.stem, pure.suffix


def _roots(connection: sqlite3.Connection, settings: UserSettings) -> list[Path]:
    """The saved scan roots and the configured Plex library root (the mutation boundaries)."""

    try:
        rows = connection.execute("SELECT path FROM scan_roots").fetchall()
    except sqlite3.OperationalError:
        rows = []
    roots = [Path(row[0]) for row in rows]
    if settings.plex_enabled and settings.plex_windows_root:
        roots.append(Path(settings.plex_windows_root))
    return roots


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args(argv)
    connection = connect_read_only(arguments.database)
    try:
        settings = saved_settings(connection)
        report = {
            "inventory": audit_inventory(connection, settings, roots=_roots(connection, settings)),
            "journal": audit_journal(connection),
        }
    finally:
        connection.close()
    arguments.output.write_text(
        json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
