"""Paths too long to write (0.8.x, unreleased; part T, setting ``over_long_paths``).

A file whose path below the library root is over 240 characters is renamed to its standard name,
shortened to fit, by every write that would otherwise keep it (``over_long_paths`` ``shorten``,
the default), or left out with a reason (``skip``); one refused file never stops a run; a kept
name that is safe ("09 F__k That.mp3") is written in place; ``library.paths.check`` finds them
library-wide and Shorten names renames exactly those. Synthetic seed only.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mutagen.id3 import ID3, POPM, TCON

from beatneat.application.over_long_paths import SKIPPED_MESSAGE
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.filesystem.long_paths import process_long_paths_enabled

TEMPLATE = "{artist} - {title}.mp3"
STANDARD = "MP3 Cleaner UAT - Synthetic Source.mp3"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" and not process_long_paths_enabled(),
    reason="the test library's paths are longer than MAX_PATH; Windows long paths are off",
)


def _tagged(path: Path, genre: str | None, *, rating: int | None = None) -> None:
    tags = ID3(path)
    tags.delall("TCON")
    if genre is not None:
        tags.add(cast(Any, TCON)(encoding=1, text=[genre]))
    if rating is not None:
        tags.add(cast(Any, POPM)(email="owner@example.invalid", rating=rating, count=7))
    tags.save(path, v2_version=3)


def _genre(path: Path) -> str | None:
    frame = ID3(path).get("TCON")
    return None if frame is None else "/".join(str(value) for value in frame.text)


def _place(seeded: UatSeedResult, relative: str, genre: str | None, **tags: Any) -> Path:
    # The relative paths are written with Windows separators; split them so Linux makes the
    # same folders (a backslash is an ordinary character in a POSIX name).
    target = seeded.media_directory.joinpath(*relative.split("\\"))
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(seeded.source_path, target)
    _tagged(target, genre, **tags)
    return target


def _long_relative(length: int) -> str:
    """A path below the library root of exactly ``length`` characters: a folder of about 120
    characters (so the standard name fits in it whole) and a long original file name."""

    folder = (
        "MainMusic\\Various Artists\\Dr. Demento 20th Anniversary Collection; The Greatest "
        "Novelty Records of All Time, Disc 1"
    )
    stem = "05 Lonnie Donegan & His Skiffle Group - Does Your Chewing Gum "
    room = length - len(folder) - 1 - len(".mp3")
    name = (stem + "Lose Its Flavour (on the Bedpost Overnight) " * 4)[:room].rstrip()
    name = name + "x" * (room - len(name)) + ".mp3"
    relative = f"{folder}\\{name}"
    assert len(relative) == length
    return relative


def _mirror(seeded: UatSeedResult, tmp_path: Path, files: list[Path], genre: str) -> Path:
    mirror_root = tmp_path / "mirror"
    for path in files:
        target = mirror_root / path.relative_to(seeded.media_directory)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
        _tagged(target, genre)
    return mirror_root


@pytest.fixture
def library(tmp_path: Path) -> Any:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-paths")
    service = AutomationService.open(seeded.app_paths)
    service.update_settings(
        {
            "path_update_mode": "standardized",
            "naming_template": TEMPLATE,
            "backup_strategy": "database_history",
        }
    )
    try:
        yield seeded, service
    finally:
        service.close()


def _scanned(service: AutomationService, *paths: Path) -> None:
    service.scan(selected_files=list(paths))


def _genre_files(
    seeded: UatSeedResult, service: AutomationService, tmp_path: Path
) -> tuple[Path, Path]:
    long_file = _place(seeded, _long_relative(242), "BadMusic", rating=196)
    normal = _place(seeded, "MainMusic\\Short\\01 Short.mp3", "BadMusic")
    _scanned(service, long_file, normal)
    mirror_root = _mirror(seeded, tmp_path, [long_file, normal], "Rock")
    service.update_settings(
        {"genre_restore_mirror_roots": [f"{seeded.media_directory}={mirror_root}"]}
    )
    return long_file, normal


@pytest.mark.parametrize("policy", ["skip", "compare"])
def test_a_taken_shorter_name_does_not_override_the_choice(
    library: Any, tmp_path: Path, policy: str
) -> None:
    seeded, service = library
    source, _ = _genre_files(seeded, service, tmp_path)
    taken = source.parent / STANDARD
    shutil.copyfile(source, taken)
    service.update_settings({"tranche_filename_collisions": policy})
    plan = service.plan_genre_repair(limit=1000)
    preview = service.preview_genre_repair(plan_id=plan["plan_id"])
    assert preview["file_count"] == 1
    assert preview["renamed_to_fit_count"] == 0
    assert source.read_bytes() == taken.read_bytes()


@pytest.mark.parametrize("late", [False, True])
def test_genre_shortening_binds_the_exact_free_name(
    library: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, late: bool
) -> None:
    from beatneat.automation import isolated_writes

    seeded, service = library
    source, _ = _genre_files(seeded, service, tmp_path)
    taken = source.parent / STANDARD
    taken.write_bytes(b"reserved")
    service.update_settings({"tranche_filename_collisions": "number"})
    plan = service.plan_genre_repair(limit=1000)
    preview = service.preview_genre_repair(plan_id=plan["plan_id"])
    expected = taken.with_stem(taken.stem + " (2)")
    assert preview["renamed_to_fit"][0]["target_path"] == str(expected)
    if late:
        capture = isolated_writes.capture_source_identity

        def arrive(path: Path) -> Any:
            if path == source and not expected.exists():
                expected.write_bytes(b"arrived later")
            return capture(path)

        monkeypatch.setattr(isolated_writes, "capture_source_identity", arrive)
    else:
        expected.write_bytes(b"arrived later")
    service.execute_genre_repair(confirmation_id=preview["confirmation_id"])
    assert source.exists() and expected.read_bytes() == b"arrived later"
    assert not taken.with_stem(taken.stem + " (3)").exists()
    assert not expected.with_stem(expected.stem + " (2)").exists()


def test_a_genre_repair_renames_a_too_long_file_to_fit_and_undo_restores_it(
    library: Any, tmp_path: Path
) -> None:
    seeded, service = library
    long_file, normal = _genre_files(seeded, service, tmp_path)
    plan = service.plan_genre_repair(limit=1000)
    preview = service.preview_genre_repair(plan_id=plan["plan_id"])
    # Flagged up front: never discovered mid-run.
    assert preview["file_count"] == 2
    assert preview["renamed_to_fit_count"] == 1
    (fit,) = preview["renamed_to_fit"]
    assert Path(fit["path"]) == long_file
    assert fit["to"] == STANDARD and fit["length"] == 242 and fit["new_length"] <= 240
    assert preview["path_skipped_count"] == 0
    assert preview["rename_note"] and "stars" in preview["rename_note"]

    result = service.execute_genre_repair(confirmation_id=preview["confirmation_id"])
    assert result["status"] == "completed", result
    assert result["written"] == 2
    renamed = long_file.parent / STANDARD
    assert not long_file.exists() and renamed.exists()
    assert len(str(renamed.relative_to(seeded.media_directory))) <= 240
    assert _genre(renamed) == "Rock" and _genre(normal) == "Rock"
    assert result["renamed_to_fit_count"] == 1
    # The file's own rating and play-count frame stays in the file (user data in the file).
    popm = ID3(renamed).getall("POPM")
    assert [(frame.rating, frame.count) for frame in popm] == [(196, 7)]
    # The Library follows the rename; the check no longer lists it.
    check = service.invoke("library.paths.check", {})
    assert check["count"] == 0

    (undo_id,) = result["undo"]["operation_ids"]
    service.undo_genre_repair(undo_id)
    assert long_file.exists() and not renamed.exists()
    assert _genre(long_file) == "BadMusic"


def test_under_skip_a_too_long_file_is_left_out_and_the_rest_written(
    library: Any, tmp_path: Path
) -> None:
    seeded, service = library
    long_file, normal = _genre_files(seeded, service, tmp_path)
    service.update_settings({"over_long_paths": "skip"})
    plan = service.plan_genre_repair(limit=1000)
    preview = service.preview_genre_repair(plan_id=plan["plan_id"])
    assert preview["file_count"] == 1
    (skipped,) = preview["path_skipped"]
    assert Path(skipped["path"]) == long_file
    assert skipped["reason"] == "path_too_long" and skipped["message"] == SKIPPED_MESSAGE
    result = service.execute_genre_repair(confirmation_id=preview["confirmation_id"])
    assert result["written"] == 1 and result["status"] == "completed"
    assert _genre(long_file) == "BadMusic" and _genre(normal) == "Rock"
    # Under skip the check still lists the file.
    check = service.invoke("library.paths.check", {})
    assert check["too_long"] == 1 and check["over_long_paths"] == "skip"


def test_a_file_refused_at_write_never_stops_the_run_and_continue_does_not_retry_it(
    library: Any, tmp_path: Path
) -> None:
    seeded, service = library
    long_file, normal = _genre_files(seeded, service, tmp_path)
    plan = service.plan_genre_repair(limit=1000)
    preview = service.preview_genre_repair(plan_id=plan["plan_id"])
    assert preview["file_count"] == 2
    # The setting changes between the preview and the write: the file is refused at write,
    # on its own, in the batch, and the rest is written.
    service.update_settings({"over_long_paths": "skip"})
    result = service.execute_genre_repair(confirmation_id=preview["confirmation_id"], batch_size=2)
    assert result["status"] == "partial"
    assert result["written"] == 1 and _genre(normal) == "Rock"
    (refused,) = result["refused"]
    assert Path(refused["path"]) == long_file and refused["reason"] == "path_too_long"
    assert result["activity_operation_id"]
    # Activity lists the file left out, with its reason.
    feed = service.invoke("history.activity", {"limit": 50})
    rows = [row for row in feed["entries"] if row.get("journal") == "workflow"]
    (row,) = [row for row in rows if "Genre repair left 1 file out" in row["title"]]
    assert row["tracks"][0]["path"] == str(long_file)
    assert SKIPPED_MESSAGE.rstrip(".") in row["tracks"][0]["detail"]
    # Continue: the file is not tried again while unchanged, and is reported again.
    again = service.execute_genre_repair(confirmation_id=preview["confirmation_id"])
    (previous,) = [item for item in again["refused"] if item.get("previously")]
    assert Path(previous["path"]) == long_file
    assert again["refused_previously"] == 1
    assert again["activity_operation_id"] is None
    events = WorkflowActivityEventStore(service.session_factory).list_recent(limit=20)
    assert sum(1 for event in events if event.operation_kind == "tool_run") == 2


def test_a_safe_kept_name_with_doubled_underscores_is_written_in_place(
    library: Any, tmp_path: Path
) -> None:
    seeded, service = library
    censored = _place(seeded, "MainMusic\\Kid Rock\\Any Given Sunday\\09 F__k That.mp3", "BadMusic")
    _scanned(service, censored)
    mirror_root = _mirror(seeded, tmp_path, [censored], "Rock")
    service.update_settings(
        {"genre_restore_mirror_roots": [f"{seeded.media_directory}={mirror_root}"]}
    )
    plan = service.plan_genre_repair(limit=1000)
    preview = service.preview_genre_repair(plan_id=plan["plan_id"])
    assert preview["file_count"] == 1 and preview["path_skipped_count"] == 0
    result = service.execute_genre_repair(confirmation_id=preview["confirmation_id"])
    assert result["status"] == "completed", result
    assert censored.exists() and _genre(censored) == "Rock"
    assert service.invoke("library.paths.check", {})["count"] == 0


@pytest.mark.allow_loopback
def test_the_library_wide_check_and_shorten_names_through_every_interface(
    library: Any, tmp_path: Path
) -> None:
    seeded, service = library
    long_file = _place(seeded, _long_relative(246), "Rock")
    censored = _place(seeded, "MainMusic\\Assorted\\Cee Lo Green - F__k You.mp3", "Rock")
    _scanned(service, long_file, censored)
    check = service.invoke("library.paths.check", {})
    assert check["checked"] == 3 and check["count"] == 1
    (item,) = check["files"]
    assert (Path(item["path"]), item["reason"], item["length"], item["limit"]) == (
        long_file,
        "path_too_long",
        246,
        240,
    )
    assert check["line"] == "1 file has a path too long to write"
    assert check["shorten"]["arguments"] == {"over_long_only": True}
    catalog = {item["name"]: item for item in service.capabilities()["operations"]}
    assert "`path_too_long`" in catalog["library.paths.check"]["summary"]
    assert "`over_long_only`" in catalog["library.rename.preview"]["summary"]
    assert "`over_long_paths`" in catalog["settings.get"]["summary"]
    assert service.invoke("settings.get")["over_long_paths"] == "shorten"

    app = create_api_app(service, api_token="test-token")
    with TestClient(app) as client:
        response = client.post(
            "/v1/library/paths/check",
            json={"reasons": ["path_too_long"]},
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 200, response.text
        assert response.json()["files"] == check["files"]

    server = create_mcp_server(service)

    async def exercise() -> dict[str, Any]:
        async with Client(server) as client:
            called = await client.call_tool("library_paths_check", {})
            assert called.is_error is False
            return dict(json.loads(called.content[0].text))  # type: ignore[union-attr]

    assert asyncio.run(exercise())["files"] == check["files"]

    # Shorten names: exactly the listed files, also under Keep current path.
    service.update_settings({"path_update_mode": "keep_current"})
    paths = [Path(item["path"]) for item in check["files"]] + [censored]
    preview = service.invoke(
        "library.rename.preview",
        {"paths": [str(path) for path in paths], "over_long_only": True},
    )
    assert preview["renamed_count"] == 1 and preview["unchanged_count"] == 1
    assert preview["renamed_to_fit_count"] == 1
    assert preview["renamed_to_fit"][0]["to"] == STANDARD
    executed = service.invoke(
        "library.rename.execute",
        {
            "paths": [str(path) for path in paths],
            "over_long_only": True,
            "confirmation_id": preview["confirmation_id"],
        },
    )
    assert executed["renamed_to_fit"] == [str(long_file)]
    assert (long_file.parent / STANDARD).exists() and censored.exists()
    assert service.invoke("library.paths.check", {})["count"] == 0
    # Keep current path without over_long_only: Rename refuses, as before.
    with pytest.raises(ValueError, match="Standardize paths"):
        service.preview_filename_rename([censored])


def test_library_rename_renames_a_path_already_too_long(library: Any) -> None:
    seeded, service = library
    long_file = _place(seeded, _long_relative(245), "Rock")
    _scanned(service, long_file)
    preview = service.preview_filename_rename([long_file])
    (change,) = preview["changes"]
    assert Path(change["target"]) == long_file.parent / STANDARD
    assert preview["renamed_to_fit_count"] == 1


def test_full_auto_previews_companions_even_when_shortening_a_kept_name(library: Any) -> None:
    seeded, service = library
    long_file = _place(seeded, "A" * 110 + "\\" + "B" * 126 + ".mp3", "Rock")
    sidecar = long_file.with_suffix(".lrc")
    sidecar.write_bytes(b"Synthetic lyrics")
    _scanned(service, long_file)
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "over_long_paths": "shorten",
            "path_update_mode": "keep_current",
        }
    )
    (plan,) = service.preview_full_auto([long_file])["preview"]["companion_moves"]
    assert plan["target_path"] == str(long_file.parent / STANDARD)
    assert plan["companions"][0]["source"]["path"] == str(sidecar)
    assert plan["companions"][0]["target_path"] == str(
        (long_file.parent / STANDARD).with_suffix(".lrc")
    )


def test_full_auto_keep_current_renames_a_too_long_file_only_under_shorten(library: Any) -> None:
    seeded, service = library
    long_file = _place(seeded, _long_relative(241), "Rock")
    _scanned(service, long_file)
    service.update_settings({"over_long_paths": "skip"})
    kept = service._apply_full_auto_filename_only(
        long_file, naming_template=TEMPLATE, path_update_mode="keep_current"
    )
    assert kept["changed"] is False and long_file.exists()
    service.update_settings({"over_long_paths": "shorten"})
    renamed = service._apply_full_auto_filename_only(
        long_file, naming_template=TEMPLATE, path_update_mode="keep_current"
    )
    assert renamed["changed"] is True and renamed["renamed_to_fit"] is True
    assert Path(renamed["target_path"]) == long_file.parent / STANDARD
    # A file that fits keeps its path under Keep current path.
    short = _place(seeded, "MainMusic\\Short\\Keep Me.mp3", "Rock")
    _scanned(service, short)
    assert service._apply_full_auto_filename_only(
        short, naming_template=TEMPLATE, path_update_mode="keep_current"
    ) == {"changed": False, "skipped": False, "message": "Filename retained by policy."}


def _identified(service: AutomationService, path: Path) -> str:
    from datetime import UTC, datetime

    from beatneat.application import uat_seed
    from beatneat.application.fingerprint_service import FingerprintService
    from beatneat.application.identification_service import IdentificationService
    from beatneat.audio.fingerprint import FingerprintAvailability, FingerprintResult
    from beatneat.db.review_repository import IdentificationReviewRepository

    class Fingerprints:
        @staticmethod
        def availability() -> FingerprintAvailability:
            return FingerprintAvailability(True, "test-adapter", "Test adapter")

        def fingerprint(self, path: Path) -> FingerprintResult:
            del path
            return FingerprintResult(uat_seed._FINGERPRINT, 3.0)

    FingerprintService(service.session_factory, Fingerprints()).fingerprint_file(path)
    IdentificationService(
        session_factory=service.session_factory,
        acoustid=uat_seed._SyntheticAcoustId(),
        musicbrainz=uat_seed._SyntheticMusicBrainz(),
        now=lambda: datetime.now(UTC),
    ).identify(path)
    with service.session_factory() as session:
        (candidate, *_rest) = IdentificationReviewRepository(session).list_current_candidates(
            path, limit=10
        )
    return str(candidate.id)


def test_review_apply_keeps_current_paths_but_renames_one_too_long_to_fit(library: Any) -> None:
    seeded, service = library
    long_file = _place(seeded, _long_relative(243), None)
    short = _place(seeded, "MainMusic\\Short\\Keep Me.mp3", None)
    _scanned(service, long_file, short)
    service.update_settings({"path_update_mode": "keep_current"})
    long_candidate = _identified(service, long_file)
    short_candidate = _identified(service, short)
    service.approve(long_file, long_candidate)
    service.approve(short, short_candidate)

    preview = service.preview_review_apply(long_file, long_candidate)
    fit = preview["renamed_to_fit"]
    assert fit is not None and fit["from"] == long_file.name
    target = Path(preview["manifest"]["target_path"])
    assert target.parent == long_file.parent and target.name == fit["to"]
    assert len(str(target.relative_to(seeded.media_directory))) <= 240
    assert preview["plex_note"]
    kept = service.preview_review_apply(short, short_candidate)
    assert Path(kept["manifest"]["target_path"]) == short

    selections = [
        {"path": str(long_file), "candidate_id": long_candidate},
        {"path": str(short), "candidate_id": short_candidate},
    ]
    bulk = service.preview_bulk_review_apply(selections)
    assert bulk["renamed_to_fit_count"] == 1 and bulk["refused_count"] == 0

    service.update_settings({"over_long_paths": "skip"})
    with pytest.raises(ValueError, match="too long"):
        service.preview_review_apply(long_file, long_candidate)
    third = _place(seeded, "MainMusic\\Short\\Keep Me Too.mp3", None)
    _scanned(service, third)
    third_candidate = _identified(service, third)
    service.approve(third, third_candidate)
    bulk = service.preview_bulk_review_apply(
        [*selections, {"path": str(third), "candidate_id": third_candidate}]
    )
    assert bulk["refused_count"] == 1 and bulk["refused"][0]["reason"] == "path_too_long"
    assert Path(bulk["refused"][0]["path"]) == long_file
    assert len(bulk["plan"]["members"]) == 2
    # One file left after the refusal: the bulk Apply says so (apply it on its own).
    with pytest.raises(ValueError, match="left out"):
        service.preview_bulk_review_apply(selections)


def _genre_plan(seeded: UatSeedResult, path: Path, relative: str | None = None) -> Any:
    from pathlib import PureWindowsPath

    from beatneat.audio.id3_writer import ManagedID3Values
    from beatneat.automation.genre_repair_operations import GenreWritePlan

    stat = path.stat()
    return GenreWritePlan(
        record_id=0,
        path=path,
        size_bytes=stat.st_size,
        modified_time_ns=stat.st_mtime_ns,
        library_root=seeded.media_directory,
        values=ManagedID3Values(
            title="Synthetic Source",
            artist="MP3 Cleaner UAT",
            album_artist="MP3 Cleaner UAT",
            album=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            date=None,
            genre="Rock",
        ),
        target_relative=PureWindowsPath(
            relative if relative is not None else str(path.relative_to(seeded.media_directory))
        ),
        row={"current": "BadMusic", "source": "test", "reason": "junk"},
    )


def test_the_writer_leaves_out_one_file_whose_path_cannot_be_written(library: Any) -> None:
    """A plan that would keep an over-long path (no planner fitted it) is left out on its own:
    the manifest's refusal never stops the batch."""

    seeded, service = library
    long_file = _place(seeded, _long_relative(244), "BadMusic")
    first = _place(seeded, "MainMusic\\Short\\01 One.mp3", "BadMusic")
    second = _place(seeded, "MainMusic\\Short\\02 Two.mp3", "BadMusic")
    _scanned(service, long_file, first, second)
    service.update_settings({"backup_directory": str(seeded.backup_directory)})
    writer = service._genre_repair()._writer()
    plans = [_genre_plan(seeded, path) for path in (first, long_file, second)]
    outcome = writer.write_isolating(
        plans, seeded.backup_directory.resolve(), service._settings(), None
    )
    assert {Path(item["path"]) for item in outcome.written["files"]} == {first, second}
    (refused,) = outcome.failed_files
    assert Path(refused["path"]) == long_file and refused["reason"] == "unsafe_path"
    assert _genre(long_file) == "BadMusic" and _genre(first) == "Rock"


def test_a_file_renamed_to_fit_keeps_its_playlist_entries(
    library: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The keep-path tools open the Plex playlist carry for a file renamed to fit: its entries
    are captured before the write and retargeted to the new name."""

    from contextlib import contextmanager

    seeded, service = library
    long_file, normal = _genre_files(seeded, service, tmp_path)
    moves: list[tuple[Path, Path | None]] = []
    scopes: list[dict[str, Any]] = []

    class Carry:
        def ensure_captured(self) -> None:
            scopes[-1]["captured"] = True

        def moved(self, source: Path, target: Path | None) -> None:
            if target != source:  # the real carry ignores a file that kept its path
                moves.append((source, target))

        def summary(self) -> dict[str, Any]:
            return {"status": "carried", "moves": len(moves)}

    class Playlists:
        @contextmanager
        def scope(self, sources: list[Path], **kwargs: Any) -> Any:
            scopes.append({"sources": list(sources), **kwargs})
            yield Carry()

    monkeypatch.setattr(service, "_plex_playlists", lambda: Playlists())
    plan = service.plan_genre_repair(limit=1000)
    preview = service.preview_genre_repair(plan_id=plan["plan_id"])
    result = service.execute_genre_repair(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    assert result["written"] == 2
    (scope,) = scopes
    assert scope["sources"] == [long_file] and scope["operation_kind"] == "genre-repair"
    assert moves == [(long_file, long_file.parent / STANDARD)]
    assert normal.exists()


@pytest.mark.parametrize("tool", ["credits", "comment_frames"])
def test_the_keep_path_tools_rename_to_fit_or_skip(library: Any, tool: str) -> None:
    """The credits and comment-frame repairs plan a too-long file renamed to fit (shorten) or
    refused on its own (skip), as every keep-path tool does (``kept_write_target``)."""

    from types import SimpleNamespace

    from beatneat.db.repositories import RootRepository

    seeded, service = library
    long_file = _place(seeded, _long_relative(247), "Rock")
    _scanned(service, long_file)
    service.update_settings(
        {"backup_directory": str(seeded.backup_directory), "rehearse_tag_writes": False}
    )

    class Changes(tuple[Any, ...]):
        """The credits plan lists its changes; the comment-frame plan's are a method."""

        def __call__(self) -> list[Any]:
            return []

    plan = SimpleNamespace(
        exact=None,
        involved_people=None,
        changes=Changes(),
        value="copied comment",
        restore_trailer_comment=None,
        document=lambda: {},
    )
    item = SimpleNamespace(path=long_file, plan=plan, record_id=1, document=lambda: {})
    operations = service._credits() if tool == "credits" else service._comment_frames()
    with service.session_factory() as session:
        roots = RootRepository(session).list_roots()

    def planned() -> Any:
        return operations._plan_file(
            item,  # type: ignore[arg-type]
            roots=roots,
            settings=service._settings(),
            integrity=(None, None),
        )

    fitted = planned()
    assert not isinstance(fitted, dict), fitted
    assert fitted.target_path == long_file.parent / STANDARD
    assert fitted.document()["target_path"] == str(long_file.parent / STANDARD)
    service.update_settings({"over_long_paths": "skip"})
    refused = planned()
    assert isinstance(refused, dict)
    assert (refused["reason"], refused["message"]) == ("path_too_long", SKIPPED_MESSAGE)
