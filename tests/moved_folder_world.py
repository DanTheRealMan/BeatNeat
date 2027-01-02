"""A made-up music folder that BeatNeat knows well, and that then moves (0.9.13)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

from sqlalchemy import text

from beatneat.application.file_checks import FileCheckMemory
from beatneat.application.moved_folder_compare import FolderComparer
from beatneat.application.moved_folder_takeover import FolderTakeover
from beatneat.audio.synthetic_media import write_flac
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.moved_folders import FolderMove, MoveSong, songs_of
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal

NOW = datetime(2026, 5, 4, 12, 0, tzinfo=UTC)
SONGS = ("Lanterns/01 Tide.flac", "Lanterns/02 Ebb.flac", "Harbour/Café Lights.flac")


_FACTS = (
    "INSERT INTO audio_quality_profiles VALUES (:key,:path,:size,:time,'1','analysed',1,'{}',"
    ":when,1.0)",
    "INSERT INTO audio_trim_findings (normalized_path,path,size_bytes,modified_time_ns,"
    "sample_rate,total_samples,keep_from,keep_to,start_reason,confidence,offer,copy_path,"
    "copy_normalized_path,audio_identity,evidence_document,found_at,state_changed_at) VALUES "
    "(:key,:path,:size,:time,44100,1000,10,1000,'silence','check','compare',:path,:key,'x','{}',"
    ":when,:when)",
    "INSERT INTO audio_trim_scans VALUES (:key,:size,:time,1,'read','{}',NULL,:when)",
    "INSERT INTO decode_verifications VALUES (:key,:path,:size,:time,'1','verified','strict',0,"
    "'{}','[]',:when,1.0,0)",
    "INSERT INTO file_comparisons (inventory_record_id,path_key,size_bytes,modified_time_ns,"
    "sha256,source,recorded_at_ns,outcome,checked_at_ns) VALUES "
    "(:record,:hash,:size,:time,:contents,'accepted',1,'same',1)",
    "INSERT INTO intake_entries VALUES (:key,:size,:time,'new',NULL)",
    "INSERT INTO lossy_origin_results VALUES (:key,:size,:time,'1','balanced','uncertain','low',"
    "NULL,'none','{}')",
    "INSERT OR IGNORE INTO media_server_history_copies (copy_id,server,server_scope,status,"
    "started_at) VALUES (:copy,'kodi',:sha,'completed','2026-05-04')",
    "INSERT INTO media_server_history_entries VALUES (:copy,:key,:path,'smb://nas/x','k',8,3,NULL)",
    "INSERT INTO provider_cache_entries (provider,cache_key,payload,retrieved_at) VALUES "
    "('sound-new-songs',:key,'{}','2026-05-04')",
    "INSERT OR REPLACE INTO inventory_custom_tag_values VALUES (:record,:key,:size,:time,"
    """'{"MOOD":"Calm"}')""",
    "INSERT OR REPLACE INTO cover_facts (inventory_record_id,size_bytes,modified_time_ns,"
    "facts_version,status,source,read_at) VALUES (:record,:size,:time,1,'no_picture','scan',"
    ":when)",
    "INSERT INTO track_measurements (track_id,kind,size_bytes,modified_time_ns,outcome,bpm,"
    "measured_at) VALUES (:record,'tempo_key',:size,:time,'measured',120.0,:when)",
    "INSERT INTO track_mood_observations (track_id,size_bytes,modified_time_ns,sha256,review_id,"
    "profile) VALUES (:record,:size,:time,:sha,:copy,'p')",
    "INSERT INTO measurement_decoder_evidence VALUES (:record,'mood',:size,:time,1,'[]',0,"
    "'interrupted')",
)
# Counters, clocks and lists that a row is only ever added to.
_ONLY_GROWS = (
    "data_generations",
    "inventory_path_history",
    "library_checkup_changed_files",
    "library_checkup_file_clock",
    "library_checkup_generations",
    "library_checkup_ranges",
    "review_decisions",
    "saved_view_custom_generation",
    "writer_leases",
)


def _meaning(value: str) -> str:
    try:
        return json.dumps(json.loads(value), sort_keys=True)
    except ValueError:
        return value


def sound_of(path: Path) -> str:
    """Stands for fpcalc: the audio frames of a synthetic FLAC file, whatever its tags say."""

    return "sound-" + hashlib.sha256(path.read_bytes()[-2_000:]).hexdigest()


def remember(service: AutomationService, *songs: Path) -> None:
    checks = FileCheckMemory(service.session_factory, may_store=True)
    for song in songs:
        _, identity = checks.recall(str(song), "file_sha256")
        digest = hashlib.sha256(song.read_bytes()).hexdigest()
        assert checks.remember(str(song), "file_sha256", {"sha256": digest}, identity)
    checks.flush()


def take_over_folder(service: AutomationService, old: Path, new: Path) -> dict[str, Any]:
    """The whole way through the operations, as another program goes it."""

    moved = service.invoke(
        "library.moved_folder.compare", {"old_folder": str(old), "new_folder": str(new)}
    )
    asked = {"move_id": moved["move_id"]}
    preview = service.invoke("library.moved_folder.takeover.preview", asked)
    assert preview["blockers"] == [], preview
    result: dict[str, Any] = service.invoke(
        "library.moved_folder.takeover.execute",
        {**asked, "confirmation_id": preview["confirmation_id"]},
    )
    return result


class World:
    """The service, the folder where the songs were and the one where they are now."""

    def __init__(self, service: AutomationService, folder: Path) -> None:
        self.service = service
        self.old, self.new = folder / "Old drive" / "Music", folder / "New drive" / "Songs"
        self.recovery = folder / "Recovery"
        self.new.parent.mkdir(parents=True)

    def write(
        self, name: str, *, root: Path | None = None, hertz: float = 440, **tags: str
    ) -> Path:
        path = (root or self.old) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        comments = {"TITLE": path.stem, "ARTIST": "Glass Owls", "ALBUM": path.parent.name, **tags}
        return write_flac(path, comments=comments, seconds=0.2 + hertz / 10_000)

    def scan(self, root: Path | None = None) -> None:
        self.service.invoke("library.scan", {"roots": [str(root or self.old)]})

    def remember(self, *names: str) -> None:
        """The SHA-256 of these songs, as a check of the files leaves it."""

        remember(self.service, *(self.old / name for name in names))

    def research(
        self, name: str, *, approve: bool = False, titles: tuple[str, ...] = ("Tide",)
    ) -> str:
        """A finished research run of one song with its proposals. Returns the first one's ID."""

        path = self.old / name
        with self.service.session_factory.begin() as session:
            record = InventoryRepository(session).get_by_path(path)
            assert record is not None
            work = IdentificationWorkRepository(session)
            work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload=sound_of(path),
                duration_seconds=9,
                generated_at=NOW,
            )
            run = work.begin_identification_run(
                inventory_record_id=record.id,
                resolver_version="20",
                scoring_policy_version="v12",
                now=NOW,
            )
            review = IdentificationReviewRepository(session)
            stored = review.replace_candidates(
                path,
                tuple(_proposal(title, n) for n, title in enumerate(titles, 1)),
                identification_run_id=run.id,
            )
            work.finish_identification_run(
                run.id,
                status="completed",
                final_disposition="review_required",
                summary="Candidates for review.",
                now=NOW,
            )
            session.execute(
                text("UPDATE inventory_records SET provider_lookup_state='completed' WHERE id=:id"),
                {"id": record.id},
            )
            if approve:
                review.approve_candidate(path, stored[0].id)
            return stored[0].id if stored else ""

    def facts(self, name: str) -> None:
        """One row in every table that keeps something for a song by its place."""

        song = self.row(self.old / name)
        when = "2026-05-04T12:00:00.000000+00:00"
        values = {
            "record": song["id"],
            "key": song["normalized_path"],
            "path": song["path"],
            "size": song["size_bytes"],
            "time": song["modified_time_ns"],
            "hash": hashlib.sha256(song["normalized_path"].encode()).digest(),
            "contents": hashlib.sha256((self.old / name).read_bytes()).digest(),
            "sha": "a" * 64,
            "copy": "b" * 32,
            "when": when,
            "number": song["id"],
        }
        with self.service.session_factory.begin() as session:
            for statement in _FACTS:
                session.execute(text(statement), values)

    def dump(self, *without: str) -> dict[str, list[tuple[Any, ...]]]:
        """Every row of the library database but for what only ever grows or counts."""

        skipped = {*_ONLY_GROWS, *without}
        with self.service.session_factory() as session:
            tables = session.scalars(
                text(
                    "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite%'"
                )
            ).all()
            found = {
                table: sorted(
                    (tuple(row) for row in session.execute(text(f"SELECT * FROM {table}"))),
                    key=repr,
                )
                for table in tables
                if table not in skipped and not table.startswith("music_folder_")
            }
        if "app_settings" in found:
            # What they say: not when, nor how it is written down, nor how often the program began.
            found["app_settings"] = [
                (row[0], _meaning(row[1]))
                for row in found["app_settings"]
                if row[0] != "startup-screen-sequence-v1"
            ]
        # Its last column counts the changes of a row.
        if "file_comparisons" in found:
            found["file_comparisons"] = [row[:-1] for row in found["file_comparisons"]]
        return found

    def move(self) -> None:
        shutil.move(self.old, self.new)

    def compare(self, **more: Any) -> FolderMove:
        comparer = FolderComparer(
            self.service.session_factory, self.service._settings(), fingerprints=sound_of
        )
        return comparer.run(str(self.old), str(self.new), **more)

    def takeover(self, **more: Any) -> FolderTakeover:
        service = self.service
        return FolderTakeover(
            service.session_factory,
            service._settings(),
            database_path=service.paths.database_path,
            data_dir=service.paths.data_dir,
            **more,
        )

    def empty_old_folder(self) -> None:
        """The old folder, there without its songs. On Linux an empty one can also be the place
        where a drive was mounted, so something else has to lie in it."""

        self.old.mkdir()
        if os.name != "nt":
            (self.old / "Notes.txt").write_text("Nothing to hear here.", encoding="utf-8")

    def take_over(self, **more: Any) -> dict[str, Any]:
        """Compare, preview, confirm."""

        move = self.compare()
        preview = self.takeover().preview(move.move_id, **more)
        assert preview["blockers"] == []
        return self.takeover().take_over(move.move_id, preview["confirmation_id"], **more)

    def undo(self, move_id: str) -> dict[str, Any]:
        preview = self.takeover().preview_undo(move_id)
        assert preview["blockers"] == []
        return self.takeover().undo(move_id, preview["confirmation_id"])

    def found(self, move: FolderMove) -> dict[str, MoveSong]:
        """What was found for each song, by its name in the old folder."""

        with self.service.session_factory() as session:
            return {
                Path(song.old_path).relative_to(self.old).as_posix(): song
                for song in songs_of(session, move.id)
            }

    def row(self, path: Path) -> dict[str, Any]:
        with self.service.session_factory() as session:
            return dict(
                session.execute(
                    text("SELECT * FROM inventory_records WHERE normalized_path=:key"),
                    {"key": normalize_path(path)},
                )
                .mappings()
                .one()
            )

    def rows(self, statement: str, **values: Any) -> list[tuple[Any, ...]]:
        with self.service.session_factory() as session:
            return [tuple(row) for row in session.execute(text(statement), values)]


def _proposal(title: str, rank: int) -> CandidateProposal:
    return CandidateProposal(
        provider="musicbrainz",
        provider_recording_id=f"rec-{title.casefold()}",
        provider_release_id="release-1",
        title=title,
        artist="Glass Owls",
        album="Lanterns",
        release_group_id=None,
        release_date="1999",
        original_release_date="1999",
        edition=None,
        source_url=None,
        confidence_score=0.9 - rank / 100,
        rank=rank,
        query_summary="Fingerprint match.",
        retrieved_at=NOW,
        recording_confidence_score=0.9 - rank / 100,
        release_confidence_score=0.45,
    )


@contextmanager
def moved_folder_world(folder: Path) -> Iterator[World]:
    world = World(AutomationService.open(AppPaths.from_base(folder / "app")), folder)
    try:
        world.service.update_settings({"backup_directory": str(world.recovery)})
        # Never look for the songs on the drives of the computer that runs the tests.
        with patch.object(os, "listdrives", lambda: [], create=True):
            yield world
    finally:
        world.service.close()  # a test may have opened it again
