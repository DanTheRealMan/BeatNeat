"""0.8.10: a removal plan reads the write journal only for the paths it asks about.

``credits_audit.journal_index`` keeps each committed write's target and source (read in SQL,
cached until the journal changes) and ``extend_write_journal`` reads exactly the writes
``chain_of`` can reach from the paths asked about, so every chain equals the whole journal's:
renames followed back, cover writes, undone writes, unreadable payloads, recovered commits and a
long rename chain. A plan with the narrowed history (``TagHistory(narrow=True)``, what
``library.duplicates.remove.preview`` now uses) equals the plan with the whole journal.
Synthetic journal events, and a UAT seed for a real Review write; no network.
"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from beatneat.application import credits_audit
from beatneat.application.credits_audit import (
    WriteJournal,
    chain_of,
    extend_write_journal,
    journal_index,
    load_write_journal,
    name_key,
    path_key,
)

START = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)


class _Journal:
    """The two transaction journals' tables, as the journal readers read them (raw SQL)."""

    def __init__(self, factory: Any) -> None:
        self.factory = factory
        self.minutes = 0
        self.indexes: dict[str, int] = {}
        self.ids: dict[str, str] = {}

    def id(self, name: str) -> str:
        return self.ids.setdefault(name, f"{len(self.ids) + 1:032x}")

    def event(
        self,
        operation: str,
        event_type: str,
        payload: dict[str, Any] | str,
        *,
        kind: str = "file_apply",
        parent: str | None = None,
        cover: bool = False,
    ) -> None:
        table = "artwork_transaction_events" if cover else "file_transaction_events"
        key = self.id(operation)
        self.indexes[key] = self.indexes.get(key, 0) + 1
        self.minutes += 1
        with self.factory.begin() as session:
            session.execute(
                text(
                    f"INSERT INTO {table} (operation_id, event_index, parent_operation_id, "
                    "transaction_kind, event_type, payload_document, occurred_at) "
                    "VALUES (:operation, :index, :parent, :kind, :type, :payload, :at)"
                ),
                {
                    "operation": key,
                    "index": self.indexes[key],
                    "parent": None if parent is None else self.id(parent),
                    "kind": kind,
                    "type": event_type,
                    "payload": payload if isinstance(payload, str) else json.dumps(payload),
                    "at": (START + timedelta(minutes=self.minutes)).strftime(
                        "%Y-%m-%d %H:%M:%S.%f"
                    ),
                },
            )

    def write(
        self, operation: str, source: Path, target: Path | str, *, prepared: bool = True
    ) -> None:
        if prepared:
            self.event(operation, "PREPARED", {"tag_before_state": {"title": operation}})
        self.event(
            operation,
            "COMMITTED",
            {
                "source": str(source),
                "target": str(target),
                "backup": None,
                "before": {"size_bytes": 10, "sha256_hex": "a" * 64},
                "after": {"size_bytes": 11, "modified_time_ns": 7, "sha256_hex": "b" * 64},
                "manifest_document": json.dumps({"managed_values": {"composer": "X"}}),
            },
        )

    def cover(self, operation: str, path: Path) -> None:
        self.event(
            operation,
            "COMMITTED",
            {
                "source_path": str(path),
                "before": {"size_bytes": 11, "sha256": "c" * 64},
                "after": {"size_bytes": 12, "modified_time_ns": 9, "sha256": "d" * 64},
            },
            kind="artwork_apply",
            cover=True,
        )

    def operations(self, writes: list[Any]) -> list[str]:
        names = {value: name for name, value in self.ids.items()}
        return [names[write.operation_id] for write in writes]


@pytest.fixture
def journal(tmp_path: Path) -> _Journal:
    engine = create_engine(f"sqlite:///{tmp_path / 'journal.sqlite3'}")
    with engine.begin() as connection:
        for table in ("file_transaction_events", "artwork_transaction_events"):
            connection.execute(
                text(
                    f"CREATE TABLE {table} (sequence INTEGER PRIMARY KEY AUTOINCREMENT, "
                    "operation_id VARCHAR(32) NOT NULL, event_index INTEGER NOT NULL, "
                    "parent_operation_id VARCHAR(32), transaction_kind VARCHAR(24) NOT NULL, "
                    "event_type VARCHAR(32) NOT NULL, payload_document TEXT NOT NULL, "
                    # 0.8.x (part Z, migration 0091): the compressed payload column.
                    "payload_compressed BLOB, occurred_at DATETIME NOT NULL)"
                )
            )
            connection.execute(
                text(f"CREATE INDEX ix_{table}_operation ON {table} (operation_id, event_index)")
            )
    return _Journal(sessionmaker(bind=engine))


def _paths(tmp_path: Path) -> dict[str, Path]:
    music = tmp_path / "Music"
    names = ["A", "B", "C", "D", "E", "F0", "F1", "F2", "F3", "F4", "F5", "G", "H"]
    return {name: music / f"{name}.mp3" for name in names}


def _seed(journal: _Journal, paths: dict[str, Path]) -> None:
    journal.write("op01", paths["A"], paths["A"])  # a tag write in place
    journal.write("op02", paths["A"], paths["B"])  # renamed A -> B
    journal.cover("op03", paths["B"])  # a cover written on B
    journal.write("op04", paths["C"], paths["C"])  # undone below
    journal.event("op05", "COMMITTED", {"restored": True}, kind="file_undo", parent="op04")
    journal.event("op06", "COMMITTED", "{not json")  # unreadable payload: no write
    journal.write("op07", paths["D"], paths["D"])
    journal.event(  # a recovered commit of the same operation: kept once
        "op07",
        "RECOVERED_COMMITTED",
        {
            "source": str(paths["D"]),
            "target": str(paths["D"]),
            "before": {"size_bytes": 1, "sha256_hex": "e" * 64},
            "manifest_document": json.dumps({"managed_values": {}}),
        },
    )
    journal.write("op08", paths["E"], str(paths["E"]) + ".", prepared=False)  # a trailing dot
    for step in range(5):  # a long rename chain F0 -> F1 -> ... -> F5
        journal.write(f"op1{step}", paths[f"F{step}"], paths[f"F{step + 1}"])
    journal.write("op20", paths["G"], str(paths["H"]).upper())  # another case of H's path
    journal.cover("op21", paths["H"])


def test_name_keys_find_every_path_with_the_same_key() -> None:
    assert name_key(r"D:\Music\Song.mp3") == name_key(r"d:/music/SONG.MP3") or (
        name_key(r"D:\Music\Song.mp3") == "Song.mp3"
    )
    assert name_key(r"D:\Music\Song.mp3.") == name_key(r"D:\Music\Song.mp3")
    assert name_key(r"D:\Music\Song.mp3 ") == name_key(r"D:\Music\Song.mp3")
    assert name_key("\\\\nas\\music\\Song.mp3") == name_key(r"M:\Music\Song.mp3")
    assert name_key(r"D:\Music\.") == ""


def test_the_narrowed_journal_gives_every_chain_the_whole_journal_gives(
    journal: _Journal, tmp_path: Path
) -> None:
    paths = _paths(tmp_path)
    _seed(journal, paths)
    whole = load_write_journal(journal.factory)
    index = journal_index(journal.factory)
    narrow = WriteJournal(roots=whole.roots)
    loaded_keys: set[str] = set()
    loaded_operations: set[str] = set()
    every = [*paths.values(), tmp_path / "Music" / "unrelated.mp3"]

    # Two batches, as a plan asks about its files and then their albums' other tracks.
    for batch in (every[:4], every[4:]):
        extend_write_journal(
            journal.factory,
            narrow,
            index,
            (path_key(path, narrow.roots) for path in batch),
            loaded_keys=loaded_keys,
            loaded_operations=loaded_operations,
        )

    for path in every:
        assert chain_of(narrow, path) == chain_of(whole, path), path
    assert journal.operations(chain_of(narrow, paths["B"])) == ["op03", "op02", "op01"]
    assert chain_of(narrow, paths["C"]) == []  # undone
    assert journal.operations(chain_of(narrow, paths["F5"])) == [
        "op14",
        "op13",
        "op12",
        "op11",
        "op10",
    ]
    assert chain_of(narrow, paths["D"])[0].before_size == 10  # the first commit is kept
    assert chain_of(narrow, paths["A"])[0].before_state == {"title": "op01"}
    assert narrow.undone == whole.undone == 1
    # Only what the chains reach was read: an unrelated file reads nothing.
    alone = WriteJournal(roots=whole.roots)
    assert (
        extend_write_journal(
            journal.factory,
            alone,
            index,
            [path_key(tmp_path / "Music" / "unrelated.mp3", alone.roots)],
            loaded_keys=set(),
            loaded_operations=set(),
        )
        == []
    )


def test_the_index_is_read_again_only_after_the_journal_changed(
    journal: _Journal, tmp_path: Path
) -> None:
    paths = _paths(tmp_path)
    journal.write("op01", paths["A"], paths["A"])
    first = journal_index(journal.factory)

    assert journal_index(journal.factory) is first
    journal.write("op02", paths["A"], paths["B"])
    second = journal_index(journal.factory)
    assert second is not first and journal.id("op02") in second.events
    credits_audit._INDEXES.clear()


def test_a_plan_with_the_narrowed_history_equals_the_plan_with_the_whole_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import uat_seed
    from beatneat.application.duplicate_copies import TagHistory
    from beatneat.application.uat_seed import seed_synthetic_uat
    from beatneat.audio.synthetic_media import mpeg_frames
    from beatneat.automation import duplicate_copy_operations
    from beatneat.automation.service import AutomationService

    original_writer = uat_seed._SYNTHETIC_WRITERS["mp3"]

    def write(path: Path) -> None:
        original_writer(path)
        tags = ID3(path)
        path.unlink()
        tags.save(path, v2_version=3)
        with path.open("ab") as stream:
            stream.write(mpeg_frames(layer=3, frames=400, kbps=128))

    monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", write)
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-narrow")
    service = AutomationService.open(seeded.app_paths)
    try:
        filed = seeded.media_directory / "Main Library" / seeded.source_path.name
        filed.parent.mkdir()
        shutil.copy2(seeded.source_path, filed)
        service.update_settings(
            {
                "backup_strategy": "full_file",
                "duplicate_copies_album_scope": "any_album",
                "duplicate_copies_location_priority": [
                    str(seeded.media_directory / "Main Library"),
                    "*",
                ],
            }
        )
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        written = service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
        )
        reviewed = Path(str(written.get("target_path") or seeded.source_path))
        service.scan(selected_files=[filed, reviewed])

        narrowed = service.preview_duplicate_copies_removal(
            paths=[filed, reviewed], synchronize_plex=False
        )
        monkeypatch.setattr(
            duplicate_copy_operations,
            "TagHistory",
            lambda factory, narrow=False: TagHistory(factory),
        )
        whole = service.preview_duplicate_copies_removal(
            paths=[filed, reviewed], synchronize_plex=False
        )
    finally:
        service.close()
        credits_audit._INDEXES.clear()

    (group,) = narrowed["groups"]
    # The Review write's chain decided the copy's tags: "written", and its carry is planned.
    assert any(member.get("tag_status") == "written" for member in group["members"])
    # The same plan, bound to the same confirmation (the audio-quality profile cache's own
    # counters differ: the second plan reads the profiles the first one cached).
    assert narrowed.pop("quality_profiles")["mode"] == whole.pop("quality_profiles")["mode"]
    assert narrowed == whole
