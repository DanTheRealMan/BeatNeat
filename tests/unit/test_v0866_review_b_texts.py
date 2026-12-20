"""Second review of the rename (0.8.66): what people read, the name checker and start-up cost.

Red tests. Everything is invented and stays in tmp_path.
"""

from __future__ import annotations

import sqlite3
import subprocess
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from scripts import rename_tooling
from tests.migration_head import HEAD_REVISION

from beatneat.cli import build_parser

ROOT = Path(__file__).resolve().parents[2]


def _commands() -> set[str]:
    parser = build_parser()
    return {
        name
        for action in parser._actions
        if isinstance(getattr(action, "choices", None), dict)
        for name in action.choices
    }


def test_the_manifest_schedule_names_the_new_command_and_one_that_exists() -> None:
    from beatneat.ui.setting_details import integrity

    text = Path(integrity.__file__).read_text(encoding="utf-8")
    assert "serve" in _commands() or "mp3-cleaner serve" not in text


def test_reports_of_the_schedule_name_the_new_command() -> None:
    sources = ("accuracy_report.py", "manifest_schedule.py")
    found = [
        name
        for name in sources
        if '"the API server (mp3-cleaner serve)"'
        in (ROOT / "src/beatneat/application" / name).read_text(encoding="utf-8")
    ]
    assert not found


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_the_guide_names_the_program_folder_setup_really_uses(
    tmp_path: Path, platform: str
) -> None:
    """The folder the guide names, ``.../BeatNeat``, is the library folder on these systems."""
    from beatneat.installer.environment import posix_locations

    found = posix_locations(platform=platform, home=tmp_path, temp=tmp_path)
    program = "~/" + found.default_install_root.relative_to(tmp_path).as_posix()
    data = "~/" + found.app_data_dir.parent.relative_to(tmp_path).as_posix()
    guide = " ".join((ROOT / "docs/user-guide.md").read_text(encoding="utf-8").split())
    start = guide.index("What will be installed")
    sentence = guide[start : start + 500]
    assert f"`{program}`" in sentence and f"`{data}`" not in sentence


@pytest.mark.parametrize("name", ["automation_token_file", "automation_playback_token_file"])
def test_a_fresh_installation_is_told_where_its_own_token_is(name: str) -> None:
    from beatneat.ui.setting_details import integrations_artists

    details: dict[str, Any] = next(
        value
        for value in vars(integrations_artists).values()
        if isinstance(value, dict) and "automation_token_file" in value
    )
    assert "DanTheRealMan\\BeatNeat" in repr(details[name]).replace("\\\\", "\\")


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("src/beatneat/ui/split.py", 'T = (\n    "Open MP3 "\n    "Cleaner again"\n)\n'),
        ("src/beatneat/installer/window.py", 'T = "Welcome to MP3 Cleaner setup"\n'),
        ("src/beatneat/ui/rules.py", 'T = "MP3 Cleaner rules decide the album"\n'),
        ("docs/wrapped.md", "Open MP3\nCleaner again.\n"),
        ("docs/space.md", "Open MP3\u00a0Cleaner again.\n"),
    ],
    ids=["split string", "setup window", "broad rule", "line break", "fixed space"],
)
def test_the_name_checker_finds_old_display_text(tmp_path: Path, path: str, text: str) -> None:
    target = tmp_path / path
    target.parent.mkdir(parents=True)
    target.write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True, capture_output=True)
    findings, _ = rename_tooling._scan(tmp_path.resolve(), rewrite=False)
    assert [item.path for item in findings] == [path]


def test_an_upgraded_windows_start_does_not_load_every_migration(tmp_path: Path) -> None:
    """The retained-program record stays for good, so this runs at each start and command."""
    from alembic.script import ScriptDirectory

    from beatneat.installer import native_backup

    (tmp_path / ".beatneat-previous.json").write_text("{}", encoding="utf-8")
    database = tmp_path / "inventory.sqlite3"
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("CREATE TABLE alembic_version (version_num TEXT)")
        connection.execute("INSERT INTO alembic_version VALUES (?)", (HEAD_REVISION,))
        connection.commit()
    paths: Any = SimpleNamespace(database_path=database, data_dir=tmp_path)
    native_backup.packaged_revision.cache_clear()
    loaded: list[datetime] = []
    original = ScriptDirectory.get_heads

    def heads(self: ScriptDirectory) -> list[str]:
        loaded.append(datetime.now(UTC))
        return original(self)

    with (
        patch.object(ScriptDirectory, "get_heads", heads),
        patch(
            "beatneat.application.diagnostics.read_schema_revision",
            return_value=("ready", HEAD_REVISION),
        ),
    ):
        assert native_backup.prepare_backup(tmp_path, paths, [], ask=lambda _: "cancel")
    native_backup.packaged_revision.cache_clear()
    assert not loaded, "every start of an upgraded program loads all migration scripts"


def test_new_evidence_in_review_carries_the_new_name() -> None:
    """The drawer can translate a caption without changing the recorded source."""
    from beatneat.application.rule_conflicts import RULE_CONFLICT_KIND, RULE_CONFLICT_SOURCE
    from beatneat.application.written_twin import WRITTEN_TWIN_EVIDENCE_SOURCE
    from beatneat.automation.serialization import jsonable
    from beatneat.domain.identification import (
        WRITTEN_TWIN_COVER_EVIDENCE_KIND,
        WRITTEN_TWIN_EVIDENCE_KIND,
        EvidenceItem,
    )
    from beatneat.messages import LANGUAGES, load_catalog, using_catalog
    from beatneat.ui.rule_names import display_evidence
    from beatneat.ui.why_evidence import evidence_labels

    assert RULE_CONFLICT_SOURCE == "BeatNeat rules"
    assert WRITTEN_TWIN_EVIDENCE_SOURCE == "BeatNeat transaction history"
    # The recording signal test also checks the audio label at creation.
    for kind, source in (
        (RULE_CONFLICT_KIND, RULE_CONFLICT_SOURCE),
        (WRITTEN_TWIN_EVIDENCE_KIND, WRITTEN_TWIN_EVIDENCE_SOURCE),
        (WRITTEN_TWIN_COVER_EVIDENCE_KIND, WRITTEN_TWIN_EVIDENCE_SOURCE),
        ("stereo_rerecording", "BeatNeat audio"),
    ):
        for stored in (source, source.replace("BeatNeat", "MP3 Cleaner")):
            item = EvidenceItem(
                source=stored,
                kind=kind,
                supports=True,
                weight=0.5,
                summary="An unchanged note",
                source_url=None,
                retrieved_at=datetime(2026, 12, 1, tzinfo=UTC),
            )
            before = jsonable(item)
            visible = display_evidence(item)
            assert evidence_labels(visible.source, visible.kind)[0] == source
            for language in LANGUAGES:
                with using_catalog(load_catalog(language)):
                    visible = display_evidence(item)
                    caption, _ = evidence_labels(visible.source, visible.kind)
                    assert "BeatNeat" in caption and caption != source
                    assert visible.source == source
                    assert item.source == stored
                    assert jsonable(item) == before
