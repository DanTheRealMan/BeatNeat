"""The SQLite guard accepts only the durable digest of an approved exact tag patch."""

from contextlib import closing
from dataclasses import replace
from pathlib import Path, PureWindowsPath
from uuid import uuid4

import pytest
from alembic import command
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.application.mutation_plan import (
    SourceIdentity,
    build_mutation_manifest,
    serialize_mutation_manifest,
)
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.db import sqlite_library
from beatneat.db.engine import register_sqlite_validation_functions
from beatneat.domain.tag_editor import TagPatch


def test_tag_authority_upgrade_downgrade_and_raw_guards(tmp_path: Path) -> None:
    database = tmp_path / "guard.sqlite3"
    config = _config(database)
    previous, revision = "0115_checkup_ranges", "0116_tag_editor_authority"
    command.upgrade(config, previous)
    command.upgrade(config, revision)
    command.downgrade(config, previous)
    with closing(sqlite_library.connect(database)) as connection:
        assert not connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'review_execution_snapshots_tag_editor_guard'"
        ).fetchone()
    command.upgrade(config, revision)

    with closing(sqlite_library.connect(database)) as connection, connection:
        register_sqlite_validation_functions(connection)
        for provider, origin, recording_id, has_patch, accepted in (
            ("tag-editor", "manual", "a" * 64, True, True),
            ("tag-editor", "manual", "b" * 64, True, False),
            ("tag-editor", "full_auto", "a" * 64, True, False),
            ("tag-editor", "manual", "a" * 64, False, False),
            ("manual-values", "manual", "a" * 64, True, False),
        ):
            decision = str(uuid4())
            candidate = f"{provider}:{decision}"
            library = tmp_path / "music"
            source = library / "Track.mp3"
            values = ManagedID3Values(
                "Track", "Artist", None, None, None, None, None, None, None, None
            )
            if has_patch:
                values = replace(values, tag_patch=TagPatch.from_mapping({"title": ("New",)}))
            plan = build_mutation_manifest(
                decision_id=decision,
                source=SourceIdentity(source, 42, 1234, "a" * 64),
                managed_values=values,
                library_root=library,
                target_relative_path=PureWindowsPath(source.name),
                backup_root=tmp_path / "recover",
            )
            manifest_id = plan.manifest_id
            digest = recording_id if recording_id == "b" * 64 else manifest_id
            connection.execute(
                """
                INSERT INTO review_decisions (
                    id, batch_id, inventory_record_id, candidate_id, path, decision, provider,
                    provider_recording_id, proposed_title, proposed_artist, confidence_score,
                    decided_at, keep_current_filename, origin
                ) VALUES (?, ?, 1, ?, ?, 'approved', ?, ?, 'Track', 'Artist',
                          1.0, '2026-11-25 00:00:00.000000', 1, ?)
                """,
                (
                    decision,
                    decision,
                    candidate,
                    str(source),
                    provider,
                    digest,
                    origin,
                ),
            )
            manifest = serialize_mutation_manifest(plan)
            statement = """
                INSERT INTO review_execution_snapshots (
                    manifest_id, decision_id, candidate_id, source_path, manifest_document,
                    apply_authorized, source_removal_authorized, created_at
                ) VALUES (?, ?, ?, ?, ?, 1, 0, '2026-11-25 00:00:00')
            """
            args = (manifest_id, decision, candidate, str(source), manifest)
            if accepted:
                connection.execute(statement, args)
            else:
                with pytest.raises(_errors(), match="exact manual Review manifest"):
                    connection.execute(statement, args)
    with pytest.raises(RuntimeError, match="authority of a confirmed tag edit"):
        command.downgrade(config, previous)
