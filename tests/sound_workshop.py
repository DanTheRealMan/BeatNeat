"""The Sound workshop's operations over synthetic songs, for the tests of 0.9.11."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import TALB, TIT2, TPE1, TPE2, TRCK
from mutagen.wave import WAVE
from sqlalchemy import text
from tests.sound_fixtures import FakeSoundEngine, write_tone

from beatneat.application.sound_readings import Silence
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation import sound_operations
from beatneat.automation.service import AutomationService
from beatneat.automation.sound_operations import SOUND_EXECUTE
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.edge_silence import EdgeQuiet


class Workshop:
    """The service with synthetic songs and a made-up engine."""

    def __init__(self, service: AutomationService, folder: Path, engine: FakeSoundEngine) -> None:
        self.service, self.folder, self.engine = service, folder, engine

    def song(self, name: str, level_db: float = -30, **shape: float) -> Path:
        return write_tone(self.folder / name, 0.6, level_db=level_db, **shape)  # type: ignore[arg-type]

    def scan(self) -> None:
        self.service.invoke("library.scan", {"roots": [str(self.folder)]})

    def request(self, *steps: dict[str, Any], **chain: Any) -> dict[str, Any]:
        scope = chain.pop("scope", {"folder": str(self.folder)})
        return {"request": {"scope": scope, "chain": {"steps": list(steps), **chain}}}

    def plan(self, *steps: dict[str, Any], **chain: Any) -> dict[str, Any]:
        return self.service.invoke("library.sound.plan", self.request(*steps, **chain))

    def check(self, *steps: dict[str, Any], **chain: Any) -> dict[str, Any]:
        earlier = chain.pop("readings_from", None)
        arguments = self.request(*steps, **chain) | {"readings_from": earlier}
        run = self.service.invoke("library.sound.check", arguments)
        done = self.service.get_operation_run(run["run_id"], wait_seconds=60)
        assert done["status"] == "completed", done.get("error")
        return done

    def rows(self, run_id: str, **more: Any) -> dict[str, Any]:
        return self.service.invoke("library.sound.rows", {"check_run_id": run_id, **more})

    def preview(self, run_id: str, chosen: dict[str, str] | None = None) -> dict[str, Any]:
        return self.service.invoke(
            "library.sound.preview", {"check_run_id": run_id, "chosen": chosen}
        )

    def album(self, *levels: float, name: str = "Album") -> list[Path]:
        """The songs of one album, tagged and in the Library."""

        folder = self.folder / name
        folder.mkdir()
        songs = []
        for number, level in enumerate(levels, 1):
            song = write_tone(folder / f"{number:02}.wav", 0.6, level_db=level)
            wave = WAVE(song)
            wave.add_tags()
            wave.tags.add(TIT2(encoding=3, text=[f"Song {number}"]))
            wave.tags.add(TALB(encoding=3, text=[name]))
            wave.tags.add(TPE1(encoding=3, text=["Band"]))
            wave.tags.add(TPE2(encoding=3, text=["Band"]))
            wave.tags.add(TRCK(encoding=3, text=[f"{number}/{len(levels)}"]))
            wave.save()
            songs.append(song)
        self.scan()
        return songs

    def settings(self, **changes: Any) -> None:
        with self.service.session_factory.begin() as session:
            repository = UserSettingsRepository(session)
            repository.save(repository.load().model_copy(update=changes))

    def end_run(self, run_id: str, status: str = "completed") -> None:
        with self.service.session_factory.begin() as session:
            session.execute(
                text(
                    "UPDATE operation_runs SET status = :status, finished_at = :at "
                    "WHERE run_id = :run"
                ),
                {"run": run_id, "status": status, "at": "2026-01-01T00:01:00+00:00"},
            )

    def begin_run(
        self,
        run_id: str,
        operation: str = SOUND_EXECUTE,
        *,
        arguments: dict[str, Any] | None = None,
        resumed_from: str | None = None,
    ) -> None:
        """The row of a run that a test does itself, without a program around it."""

        with self.service.session_factory.begin() as session:
            session.execute(
                text(
                    "INSERT INTO operation_runs (run_id, operation, status, transport, "
                    "arguments_document, progress_document, segments_document, segment, "
                    "item_count, submitted_at, started_at, updated_at) VALUES (:run, :operation, "
                    "'running', 'test', :arguments, :progress, '[]', 1, 0, :at, :at, :at)"
                ),
                {
                    "run": run_id,
                    "operation": operation,
                    "arguments": json.dumps(arguments or {}),
                    "progress": json.dumps({"resumed_from": resumed_from} if resumed_from else {}),
                    "at": "2026-01-01T00:00:00+00:00",
                },
            )

    def write(self, run_id: str, chosen: dict[str, str] | None = None) -> dict[str, Any]:
        """Preview and write. The run as it ended."""

        answer = self.preview(run_id, chosen)
        run = self.service.invoke(
            "library.sound.execute", {"confirmation_id": answer["confirmation_id"]}
        )
        done = self.service.get_operation_run(run["run_id"], wait_seconds=60)
        assert done["status"] == "completed", done.get("error")
        return done


@contextmanager
def open_workshop(folder: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Workshop]:
    engine = FakeSoundEngine()
    monkeypatch.setattr(sound_operations, "sound_engine", lambda _settings: engine)
    monkeypatch.setattr(
        sound_operations,
        "read_silence",
        lambda _settings: lambda _path, _stop: Silence(EdgeQuiet(), EdgeQuiet(), -20, -20),
    )
    seeded = seed_synthetic_uat(folder / "mp3-cleaner-uat-sound")
    songs = seeded.media_directory / "Workshop"
    songs.mkdir()
    with closing(AutomationService.open(seeded.app_paths)) as service:
        yield Workshop(service, songs, engine)
