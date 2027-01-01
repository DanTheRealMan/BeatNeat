"""Five kinds of change on a small made-up library, for the tests that close a program in the middle
of one (0.9.11)."""

from __future__ import annotations

import time
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.naming_fixtures import named_library
from tests.unit.application.lossless_conversion_support import write_wav
from tests.unit.automation.test_v0764_reviewed_cover_kept_album import _png

from beatneat import cli
from beatneat.application.upgrade_reservation import API_SERVER_KIND
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.automation import tag_editor_batches
from beatneat.automation.cover_only_runs import COVER_BATCH_EXECUTE
from beatneat.automation.service import AutomationService
from beatneat.automation.tag_editor_batches import TAG_BATCH_APPLY, TAG_BATCH_PREVIEW
from beatneat.config import AppPaths
from beatneat.db.writer_lease import live_holder
from beatneat.writing_authority import WritingAuthority

KINDS = ("tags", "rename", "conversion", "covers", "playlist")
# How many file steps are made before the program is closed: the only one of a playlist file, a
# later song of the others.
AT_STEP = {"playlist": 1}
ALBUMS = 5
# A large tag edit stops between two groups of songs.
GROUP = 2
WAIT = 90


class ClosingLibrary:
    """Songs, a playlist and a picture, and one confirmed change of each kind."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.paths = AppPaths.from_base(base / "app")
        self.music, self.out = base / "Music", base / "Out"
        settings = {"tag_editor_enabled": True, "embed_artwork": True, "conversion_workers": 1}
        with named_library(base, **settings) as library:
            self.songs = [
                song
                for number in range(ALBUMS)
                for song in library.album(f"Intake/{number}", 2, album=f"Album {number}")
            ]
        self.out.mkdir()
        (self.music / "Raw").mkdir()
        self.raw = [self.music / "Raw" / f"Take {number}.wav" for number in range(ALBUMS)]
        for number, song in enumerate(self.raw):
            write_wav(song, seed=number)
        self.list = self.music / "Drive.m3u8"
        self.list.write_text(
            "#EXTM3U\n" + "\n".join(self.below(song) for song in self.songs) + "\n",
            encoding="utf-8",
        )
        self.picture = base / "front.png"
        self.picture.write_bytes(_png("navy", size=500))
        self.old = self.files()

    def below(self, song: Path) -> str:
        return song.relative_to(self.music).as_posix()

    def files(self) -> dict[str, str]:
        return {
            path.relative_to(self.base).as_posix(): sha256(path.read_bytes()).hexdigest()
            for folder in (self.music, self.out)
            for path in sorted(folder.rglob("*"))
            if path.is_file()
        }

    def planned(self, kind: str, service: AutomationService) -> tuple[str, dict[str, Any]]:
        """Preview the change with the service that will make it: the operation and its answer."""

        plan: Any
        if kind == "tags":
            tracks = [
                {"inventory_id": service.get_inventory(song)["id"], "path": str(song)}
                for song in self.songs
            ]
            actions = [{"action": "case", "field": "title", "mode": "upper"}]
            plan = _result(service, TAG_BATCH_PREVIEW, {"tracks": tracks, "actions": actions})
            return TAG_BATCH_APPLY, {"confirmation_id": plan["confirmation_id"]}
        if kind == "rename":
            plan = _result(service, "library.rename.batch.preview", {})
            return "library.rename.batch.execute", {"confirmation_id": plan["confirmation_id"]}
        if kind == "conversion":
            if not FfmpegCodec().availability().available:
                pytest.skip("FFmpeg and FFprobe are required for synthetic conversion.")
            asked = {"scope": {"paths": list(map(str, self.raw))}, "location": "replace"}
            plan = _result(service, "library.convert_formats.preview", {"request": asked})
            return "library.convert_formats.execute", {"confirmation_id": plan["confirmation_id"]}
        if kind == "covers":
            albums = [
                {
                    "path": str(song),
                    "confirmation_id": service.preview_cover_only(
                        song, image_path=str(self.picture)
                    )["confirmation_id"],
                }
                for song in self.songs[::2]
            ]
            return COVER_BATCH_EXECUTE, {"albums": albums, "synchronize_plex": False}
        target = self.out / "Car.m3u8"
        plan = _result(
            service,
            "library.playlists.export.preview",
            {"playlist": f"file:{self.list}", "format": "m3u8", "path": str(target)},
        )
        return "library.playlists.export.execute", {"confirmation_id": plan["confirmation_id"]}

    def the_next_program_finds_nothing_to_repair(self) -> AutomationService:
        """Start the next background server on it. Its service, for the caller to close."""

        database = self.paths.database_path
        assert live_holder(database) is None, "writing was not given back"
        service = AutomationService.open(self.paths)
        files, journals = self.files(), journal_rows(service)
        lease = cli._start_writer_lease(service, API_SERVER_KIND, "automation api")
        try:
            assert lease.held or lease.acquire()
            assert service.writer_readiness is not None
            assert service.writer_readiness.wait_for_recovery(timeout=WAIT)
            assert (self.files(), journal_rows(service)) == (files, journals)
        except BaseException:
            lease.stop()
            service.close()
            raise
        service.writer_lease = lease
        return service


def _result(service: AutomationService, operation: str, arguments: dict[str, Any]) -> Any:
    answer = service.invoke(operation, arguments)
    if answer.get("run_id") and "confirmation_id" not in answer:
        answer = service.get_operation_run(answer["run_id"], wait_seconds=WAIT)["result"]
    return answer


def journal_rows(service: AutomationService) -> dict[str, int]:
    """How many steps each journal of file changes has."""

    with service.session_factory() as session:
        names = session.execute(
            text(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name GLOB '*_events' "
                "AND name <> 'workflow_activity_events'"
            )
        ).scalars()
        return {
            name: int(session.execute(text(f"SELECT count(*) FROM {name}")).scalar_one())
            for name in names
        }


def small_groups(patch: pytest.MonkeyPatch) -> None:
    """Before the change is planned: more than one group, so that a stop has where to stop."""

    patch.setattr(tag_editor_batches, "CHUNK_TRACKS", GROUP)


def slow_steps(
    patch: pytest.MonkeyPatch, reached: Callable[[], None], *, nth: int, seconds: float = 0.15
) -> None:
    """A slow drive: every change of a file takes a while. ``reached`` hears of the ``nth``."""

    enter = WritingAuthority._enter
    steps: list[int] = []

    def entered(self: WritingAuthority) -> bool:
        admitted = enter(self)
        if admitted:
            steps.append(1)
            if len(steps) == nth:
                reached()
            time.sleep(seconds)
        return admitted

    patch.setattr(WritingAuthority, "_enter", entered)


__all__ = ["AT_STEP", "KINDS", "ClosingLibrary", "journal_rows", "slow_steps", "small_groups"]
