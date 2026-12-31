"""0.9.10: one loudness measurement serves another method, level and target.

The audio is synthetic and the measurement is saved by hand, so no decoder is needed.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Iterator
from contextlib import closing, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from beatneat.application.mutation_plan import PathIdentity
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.loudness import LoudnessMeasurement
from beatneat.automation.audio_leveling_operations import (
    ALBUM_INCOMPLETE,
    ALBUM_NONE,
    ALBUM_NOT_MEASURED,
    ALBUM_SIZE,
    AudioLevelingOperations,
    BoundLeveling,
    MeasuredLevel,
)
from beatneat.automation.leveling_review import (
    LevelingChoice,
    LevelingPreview,
    LevelingReview,
    change_key,
    preview_leveling,
)
from beatneat.automation.loudness_operations import _directory_media, _group_key
from beatneat.automation.service import AutomationService
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.domain.audio_leveling import LevelingMethod, LevelingMode
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.filesystem.discovery import discover_media_entries

if sys.platform == "win32":
    import _winapi


@pytest.fixture
def library(tmp_path: Path) -> Iterator[Any]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-leveling-review")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        yield service, seeded.media_directory


class _Run:
    """A finished measurement of files that this test puts into the Library itself."""

    def __init__(self, service: AutomationService, folder: Path, *, options: Any = None) -> None:
        self.service, self.folder = service, folder
        self.run_id = "a" * 32
        self.options = {"method": "tags", "mode": "track", "target_lufs": -18} | (options or {})
        self.operations = AudioLevelingOperations(service)
        self.rows: list[MeasuredLevel] = []
        # Tracks of the scope that the method does not read at all.
        self.unsupported = 0
        self.begun = False

    def track(self, name: str, lufs: float, peak: float = 0.3, **facts: Any) -> Path:
        path = self.folder / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(name.encode())
        number = len(self.rows) + 1
        album = facts.pop("album", None)
        found = path.stat()
        with self.service.session_factory.begin() as session:
            record = InventoryRecordModel(
                path=str(path),
                normalized_path=normalize_path(path),
                filename=path.name,
                size_bytes=found.st_size,
                modified_time_ns=found.st_mtime_ns,
                status="scanned",
                discovered_at=datetime(2026, 1, 1, tzinfo=UTC),
                album=album,
                artist="Mara Quill",
                album_artist="Mara Quill",
                track_number=facts.pop("number", number),
                track_total=facts.pop("total", None),
            )
            session.add(record)
            session.flush()
            key = _group_key(record)
        codec = facts.pop("codec", path.suffix.lstrip("."))
        old = facts.pop("before_0910", False)
        self.rows.append(
            MeasuredLevel(
                source=path,
                album_key=key,
                status="measured",
                identity=PathIdentity(
                    path=path,
                    size_bytes=found.st_size,
                    modified_time_ns=found.st_mtime_ns,
                    sha256_hex=hashlib.sha256(name.encode()).hexdigest(),
                ),
                loudness=LoudnessMeasurement(((round(lufs * 1000), 10),), peak),
                codec=None if old else codec,
                integrated_lufs=None if old else lufs,
                **facts,
            )
        )
        return path

    def begin(self, arguments: dict[str, Any] | None = None) -> None:
        self._write(
            "INSERT INTO operation_runs (run_id, operation, status, transport, "
            "arguments_document, progress_document, segments_document, segment, item_count, "
            "submitted_at, started_at, updated_at) VALUES (:run, "
            "'library.leveling.measure', 'running', 'test', :arguments, '{}', '[]', 1, 0, "
            "'2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00', "
            "'2026-01-01T00:00:00+00:00')",
            arguments=json.dumps(arguments or {}),
        )
        self.begun = True

    def save(self, first: int, last: int) -> None:
        found = [
            {"run": self.run_id, "source": normalize_path(row.source), "doc": row.model_dump_json()}
            for row in self.rows[first:last]
        ]
        with self.service.session_factory.begin() as session:
            session.execute(
                text(
                    "INSERT INTO audio_leveling_measurements "
                    "(run_id, source_path, measurement_document) VALUES (:run, :source, :doc) "
                    "ON CONFLICT(run_id, source_path) DO NOTHING"
                ),
                found,
            )

    def _write(self, statement: str, **values: Any) -> None:
        with self.service.session_factory.begin() as session:
            session.execute(text(statement), {"run": self.run_id, **values})

    def result(self) -> dict[str, Any]:
        both, aac = "album_and_tags", self.options.pop("aac_gain", "lossless_gain")
        return {
            "total": len(self.rows) + self.unsupported,
            "potential_count": len(self.rows),
            "source_keys": [normalize_path(row.source) for row in self.rows],
            "options": {
                "missing_only": True,
                "allow_lossy_reencode": False,
                "physical_both": both,
                "aac_gain": aac,
                **self.options,
            },
            "ffmpeg": "ffmpeg",
            "fpcalc": "fpcalc",
        }

    def finish(self) -> LevelingReview:
        if not self.begun:
            self.begin()
        self._write(
            "UPDATE operation_runs SET status = 'completed', result_document = :result, "
            "finished_at = '2026-01-01T00:01:00+00:00' WHERE run_id = :run",
            result=json.dumps(self.result()),
        )
        self.save(0, len(self.rows))
        return LevelingReview(
            self.service.session_factory,
            self.service.get_operation_run(self.run_id, items_limit=0),
        )

    def preview(self, **choice: Any) -> dict[str, Any]:
        return preview_leveling(
            self.operations, LevelingPreview(measurement_run_id=self.run_id, **choice)
        )

    def bound(self, preview: dict[str, Any]) -> BoundLeveling:
        return BoundLeveling.model_validate_json(
            self.operations.store.load_plan(preview["confirmation_id"])
        )


def _gains(review: LevelingReview, **choice: Any) -> dict[str, Any]:
    found = review.rows(LevelingChoice(**choice))
    return {item.source.name: item for item in found.items}


def test_another_target_uses_the_same_readings_and_reads_no_file(
    library: Any, monkeypatch: Any
) -> None:
    run = _Run(*library)
    run.track("01 Loud.flac", -9.0)
    run.track("02 Quiet.flac", -24.0, peak=0.9)
    review = run.finish()

    def never(_path: Path) -> None:
        raise AssertionError("A list reads no file.")

    monkeypatch.setattr(
        "beatneat.automation.audio_leveling_operations.capture_file_identity", never
    )
    now = _gains(review)
    assert (now["01 Loud.flac"].track_gain_db, now["01 Loud.flac"].status) == (-9.0, "ready")
    assert now["01 Loud.flac"].measured_lufs == -9.0
    # A peak close to full scale limits how much louder a track may get.
    assert now["02 Quiet.flac"].peak_limited and now["02 Quiet.flac"].track_gain_db < 0
    other = _gains(review, target_lufs=-14)
    assert other["01 Loud.flac"].track_gain_db == -5.0
    assert change_key(other["01 Loud.flac"]) != change_key(now["01 Loud.flac"])


def test_the_plan_binds_only_the_ticked_changes_as_they_were_listed(library: Any) -> None:
    run = _Run(*library)
    first, second, third, fourth = (
        run.track(f"0{number} Song.flac", -10.0 - number) for number in range(1, 5)
    )
    review = run.finish()
    listed = _gains(review, target_lufs=-14)
    chosen = {str(path): change_key(listed[path.name]) for path in (first, second, third)}
    # One file changed on disk, and one was listed with another change.
    second.write_bytes(b"another take")
    chosen[str(third)] = change_key(_gains(review)[third.name])
    preview = run.preview(target_lufs=-14, chosen=chosen)
    assert preview["ready_count"] == 1 and "items" not in preview
    assert set(preview["left_out"]) == {str(second), str(third)}
    assert "changed after" in preview["left_out"][str(second)]
    assert "no longer the one that was listed" in preview["left_out"][str(third)]
    bound = run.bound(preview)
    assert [item.source for item in bound.items] == [first] and bound.options.target_lufs == -14
    assert fourth not in {item.source for item in bound.items}

    # Without ticks every change is planned, and each names its key for the next call.
    everything = run.preview(target_lufs=-14)
    assert everything["ready_count"] == 3
    assert everything["items"][0]["change"] == chosen[str(first)]


def test_a_file_that_the_library_knows_differently_is_held_in_the_list(library: Any) -> None:
    run = _Run(*library)
    run.track("01 Song.flac", -12.0)
    gone = run.track("02 Song.flac", -12.0)
    written = run.track("03 Song.flac", -12.0)
    review = run.finish()
    assert {item.status for item in _gains(review).values()} == {"ready"}
    with run.service.session_factory.begin() as session:
        for path, change in ((gone, {"status": "unavailable"}), (written, {"size_bytes": 7})):
            session.query(InventoryRecordModel).filter_by(
                normalized_path=normalize_path(path)
            ).update(change)
    review.refresh()
    now = _gains(review)
    assert now["01 Song.flac"].status == "ready"
    assert "no longer in the Library" in now["02 Song.flac"].reason
    assert "changed after it was measured" in now["03 Song.flac"].reason
    chosen = {str(gone): "x", str(written): "x"}
    preview = run.preview(chosen=chosen)
    assert preview["confirmation_id"] is None and set(preview["left_out"]) == set(chosen)


@pytest.mark.parametrize("method", ["mp3", "tags"])
def test_skipped_files_are_named_and_never_decoded(
    library: Any, method: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.audio.lossless_codec import FfmpegCodec
    from beatneat.audio.synthetic_media import write_flac, write_wav

    service, folder = library
    paths = [write_wav(folder / "Wind.wav")]
    if method == "mp3":
        paths.append(write_flac(folder / "Rain.flac"))
    service.scan(selected_files=paths)
    monkeypatch.setattr(FfmpegCodec, "probe", lambda *_a, **_k: pytest.fail("not eligible"))
    request = {"scope": {"paths": list(map(str, paths))}, "method": method}
    measured = service.invoke("library.leveling.measure", {"request": request})
    assert measured["status"] == "completed"
    assert measured["result"]["measured"] == measured["result"]["potential_count"] == 0
    preview = service.invoke("library.leveling.preview", {"measurement_run_id": measured["run_id"]})
    assert preview["confirmation_id"] is None
    assert len(preview["items"]) == len(paths)
    assert {row["source"] for row in preview["items"]} == set(map(str, paths))
    assert all(row["status"] == "skipped" and row["reason"] for row in preview["items"])
    if method == "mp3":
        review = LevelingReview(service.session_factory, measured)
        again = _gains(review, method="tags")
        assert again["Rain.flac"].status == "skipped" and "again" in again["Rain.flac"].reason
        assert "format" in again["Wind.wav"].reason


def test_lossless_gain_reuses_a_tags_measurement_where_it_can(library: Any) -> None:
    run = _Run(*library)
    run.track("01 Song.mp3", -10.0)
    run.track("02 Song.m4a", -10.0, codec="aac")
    run.track("03 Song.m4a", -10.0, codec="alac")
    run.track("04 Song.flac", -10.0)
    run.track("05 Song.mp3", -10.0, before_0910=True)
    review = run.finish()
    assert {item.status for item in _gains(review).values()} == {"ready"}
    now = _gains(review, method="mp3")
    assert now["01 Song.mp3"].gain_method == "mp3_frame_gain"
    assert now["01 Song.mp3"].applied_gain_db == pytest.approx(-9.03, abs=0.01)
    # Nobody checked every frame of this AAC file, so its audio stays as it is.
    assert now["02 Song.m4a"].gain_method == "tags"
    assert "not checked for lossless gain" in now["02 Song.m4a"].reason
    assert (now["03 Song.m4a"].status, now["04 Song.flac"].status) == ("skipped", "skipped")
    assert "FLAC file is left unchanged" in now["04 Song.flac"].reason
    assert now["05 Song.mp3"].status == "blocked"
    with pytest.raises(ValueError, match="own measurement"):
        review.rows(LevelingChoice(method=LevelingMethod.REENCODE))


def test_opus_uses_its_own_tags_at_the_broadcast_level_only(library: Any) -> None:
    run = _Run(*library)
    run.track("01 Song.opus", -10.0)
    run.track("02 Song.opus", -10.0, before_0910=True)
    review = run.finish()
    assert not _gains(review)["01 Song.opus"].native_r128
    now = _gains(review, target_lufs=-23)
    assert now["01 Song.opus"].native_r128 and now["02 Song.opus"].status == "blocked"
    assert _gains(review)["02 Song.opus"].measured_lufs == -10.0


def _album(run: _Run, *, lufs: tuple[float, ...] = (-9.0, -13.0)) -> list[Path]:
    return [
        run.track(
            f"Paper Moons/0{number} Song.mp3",
            level,
            album="Paper Moons",
            number=number,
            total=len(lufs),
        )
        for number, level in enumerate(lufs, start=1)
    ]


def test_an_album_shares_one_gain_and_is_written_whole(library: Any, monkeypatch: Any) -> None:
    run = _Run(*library, options={"mode": "album"})
    paths = _album(run)
    review = run.finish()
    listed = _gains(review)
    gains = {item.album_gain_db for item in listed.values()}
    assert len(gains) == 1 and listed["01 Song.mp3"].album_membership
    assert {item.track_gain_db for item in listed.values()} == {None}
    part = {str(paths[0]): change_key(listed["01 Song.mp3"])}
    preview = run.preview(chosen=part)
    assert "Tick every track of the album" in preview["left_out"][str(paths[0])]
    whole = {str(path): change_key(listed[path.name]) for path in paths}
    assert run.preview(chosen=whole)["ready_count"] == 2
    # A file of the album changed: the other track is not written alone.
    paths[1].write_bytes(b"another take")
    preview = run.preview(chosen=whole)
    assert preview["ready_count"] == 0 and len(preview["left_out"]) == 2

    # Track gains were measured: an album gain compares the album tags of each file first.
    checked: list[str] = []
    monkeypatch.setattr(
        "beatneat.automation.leveling_review.require_scanned_album_tags",
        lambda record: checked.append(record.filename),
    )
    assert run.preview(chosen=whole, mode=LevelingMode.ALBUM) and checked == []


def test_an_album_gain_of_a_track_measurement_checks_the_album_tags(
    library: Any, monkeypatch: Any
) -> None:
    run = _Run(*library)
    paths = _album(run)
    review = run.finish()
    listed = _gains(review, mode="album")
    chosen = {str(path): change_key(listed[path.name]) for path in paths}
    checked: list[str] = []
    monkeypatch.setattr(
        "beatneat.automation.leveling_review.require_scanned_album_tags",
        lambda record: checked.append(record.filename),
    )
    assert run.preview(mode="album", chosen=chosen)["ready_count"] == 2
    assert checked == ["01 Song.mp3", "02 Song.mp3"]

    def differs(_record: Any) -> None:
        raise ValueError("Album tags changed since the Library scan. Scan the folder again.")

    monkeypatch.setattr("beatneat.automation.leveling_review.require_scanned_album_tags", differs)
    preview = run.preview(mode="album", chosen=chosen)
    assert preview["ready_count"] == 0
    assert "Album tags changed" in preview["left_out"][str(paths[0])]


def test_only_tracks_without_tags_can_be_chosen_after_measuring(library: Any) -> None:
    run = _Run(*library, options={"missing_only": False})
    tagged = run.track("01 Tagged.flac", -10.0, existing_tags=("REPLAYGAIN_TRACK_GAIN",))
    plain = run.track("02 Plain.flac", -10.0)
    review = run.finish()
    listed = _gains(review)
    chosen = {str(path): change_key(listed[path.name]) for path in (tagged, plain)}
    now = _gains(review, missing_only=True)
    assert (now[tagged.name].status, now[plain.name].status) == ("skipped", "ready")
    assert now[tagged.name].reason == "This track already has loudness tags."
    preview = run.preview(chosen=chosen, missing_only=True)
    assert preview["left_out"] == {str(tagged): "This track already has loudness tags."}
    assert [item.source for item in run.bound(preview).items] == [plain]
    assert run.preview(chosen=chosen)["ready_count"] == 2


def test_a_track_skipped_for_its_tags_says_that_it_was_not_measured(library: Any) -> None:
    run = _Run(*library, options={"missing_only": True})
    tagged = run.track("01 Tagged.flac", -10.0)
    run.rows[0] = run.rows[0].model_copy(
        update={
            "status": "skipped",
            "loudness": None,
            "integrated_lufs": None,
            "reason": "This track already has loudness tags.",
        }
    )
    review = run.finish()
    assert _gains(review)[tagged.name].reason == "This track already has loudness tags."
    now = _gains(review, missing_only=False)[tagged.name]
    assert now.status == "skipped" and "was not measured" in str(now.reason)


@pytest.mark.parametrize("mode", ["album", "both"])
def test_an_unknown_file_in_the_album_folder_holds_the_album_before_it_is_written(
    library: Any, mode: str
) -> None:
    run = _Run(*library, options={"mode": mode})
    paths = _album(run)
    other = run.track("Other/01 Alone.mp3", -12.0)
    review = run.finish()
    listed = _gains(review)
    chosen = {str(path): change_key(listed[path.name]) for path in (*paths, other)}
    paths[0].with_name("03 New.mp3").write_bytes(b"not scanned yet")
    preview = run.preview(chosen=chosen)
    assert set(map(str, paths)) <= set(preview["left_out"])
    assert "doesn't know “03 New.mp3” in the album" in preview["left_out"][str(paths[0])]
    (paths[0].parent / "CD 2").mkdir()
    for name in ("CD 2/01 New.mp3", "04 New.mp3"):
        (paths[0].parent / name).write_bytes(b"not scanned yet")
    preview = run.preview(chosen=chosen)
    assert "doesn't know “03 New.mp3” and 2 more in the" in preview["left_out"][str(paths[1])]
    assert str(other) not in preview["left_out"] or mode == "album"
    # The whole measurement is planned as before 0.9.10: no album gain for this album.
    items = {Path(item["source"]).name: item for item in run.preview()["items"]}
    assert items[paths[0].name]["album_gain_db"] is None


def _extras(folder: Path, elsewhere: Path) -> list[Path]:
    """What stands in some album folders and never gets into the Library, and one junction."""

    (folder / "Bonus.mp3").mkdir()
    (folder / ".CD 3").mkdir()
    (folder / ".CD 3" / "01 Hidden.mp3").write_bytes(b"hidden")
    (folder / ".04 Hidden.mp3").write_bytes(b"hidden")
    (folder / "Cover.jpg").write_bytes(b"picture")
    elsewhere.mkdir()
    (elsewhere / "01 Other.mp3").write_bytes(b"other")
    with suppress(OSError):  # links need a right that not every Windows user has
        (folder / "Linked.mp3").symlink_to(elsewhere / "01 Other.mp3")
        (folder / "CD 4").symlink_to(elsewhere, target_is_directory=True)
    if sys.platform != "win32":
        return []
    _winapi.CreateJunction(str(elsewhere), str(folder / "CD 2"))
    return [folder / "CD 2" / "01 Other.mp3"]


@pytest.mark.parametrize("hidden", [False, True])
def test_the_album_folder_is_read_as_the_scan_reads_it(tmp_path: Path, hidden: bool) -> None:
    folder = tmp_path / "Paper Moons"
    (folder / "CD 1").mkdir(parents=True)
    for name in ("CD 1/01 Song.mp3", "02 Song.flac"):
        (folder / name).write_bytes(b"song")
    _extras(folder, tmp_path / "Elsewhere")
    scan = discover_media_entries(
        OperationScope(roots=(ScanRoot(folder),)), include_hidden_folders=hidden
    )
    expected = {normalize_path(path) for path, _listed in scan}
    assert _directory_media(folder, hidden_folders=hidden) == expected
    assert len(expected) == 2 + hidden + (sys.platform == "win32")
    with pytest.raises(OSError):
        _directory_media(tmp_path / "Gone", hidden_folders=hidden)


@pytest.mark.parametrize("mode", ["album", "both"])
def test_what_the_scan_leaves_out_does_not_hold_an_album(library: Any, mode: str) -> None:
    run = _Run(*library, options={"mode": mode})
    paths = _album(run)
    # A junction is scanned: what it holds is known, or named until it is.
    through = _extras(paths[0].parent, run.folder / "Elsewhere")
    listed = _gains(run.finish())
    chosen = {str(path): change_key(listed[path.name]) for path in paths}
    if through:
        reason = run.preview(chosen=chosen)["left_out"][str(paths[0])]
        assert f"“{Path('CD 2', '01 Other.mp3')}”" in reason
        run.track(str(through[0].relative_to(run.folder)), -12.0, album="Another")
    preview = run.preview(chosen=chosen)
    assert preview["left_out"] == {} and preview["ready_count"] == 2
    assert all(item.album_gain_db is not None for item in run.bound(preview).items)


def test_a_track_with_two_files_names_both(library: Any) -> None:
    run = _Run(*library, options={"mode": "album"})
    paths = _album(run)
    run.track("Paper Moons/01 Song (copy).mp3", -9.0, album="Paper Moons", number=1, total=2)
    review = run.finish()
    assert {str(item.reason) for item in _gains(review).values()} == {
        "“01 Song (copy).mp3” and “01 Song.mp3” are both track 1 of this album. Correct the track "
        "number or remove one of the files, scan the folder and measure again. Or level by track."
    }
    left_out = run.preview(chosen={str(paths[1]): "0" * 16})["left_out"]
    assert "are both track 1" in left_out[str(paths[1])]
    # The same words for a plan of the whole measurement.
    assert "are both track 1" in run.preview()["items"][0]["reason"]


def test_an_album_without_one_gain_says_what_helps(library: Any) -> None:
    run = _Run(*library, options={"mode": "album"})
    run.track("Single/01 Only.mp3", -9.0, album="Single", number=1)
    run.track("Gap/01 First.mp3", -9.0, album="Gap", number=1)
    run.track("Gap/03 Third.mp3", -9.0, album="Gap", number=3)
    run.track("Quiet/01 Song.mp3", -9.0, album="Quiet", number=1)
    run.track("Quiet/02 Broken.mp3", -9.0, album="Quiet", number=2)
    run.rows[-1] = run.rows[-1].model_copy(
        update={"status": "blocked", "reason": "Not audio.", "loudness": None}
    )
    for number in (1, 2):
        run.track(f"Part/0{number} Part.mp3", -9.0, album="Part", number=number)
    run.track("Part/03 Part.mp3", -9.0, album="Part", number=3)
    run.rows.pop()  # in the Library, but it was not measured
    run.track("Loose.mp3", -9.0)
    items = _gains(review := run.finish())
    assert items["01 Only.mp3"].reason == ALBUM_SIZE
    assert items["01 First.mp3"].reason == items["03 Third.mp3"].reason == ALBUM_INCOMPLETE
    assert "a reading of “02 Broken.mp3”" in str(items["01 Song.mp3"].reason)
    assert items["02 Broken.mp3"].reason == "Not audio."
    assert items["01 Part.mp3"].reason == ALBUM_NOT_MEASURED
    assert items["Loose.mp3"].reason == ALBUM_NONE
    # Each track still gets its own gain.
    assert _gains(review, mode="track")["01 Only.mp3"].status == "ready"


def test_a_plan_reports_how_far_it_is_and_stops_when_asked(library: Any) -> None:
    run = _Run(*library)
    for number in range(1, 5):
        run.track(f"0{number} Song.flac", -12.0)
    run.finish()

    class _Controls:
        def __init__(self, stop_at: int) -> None:
            self.stop_at, self.told = stop_at, list[tuple[int, int]]()

        def position_progress(self, done: int, total: int, _current: str = "") -> None:
            self.told.append((done, total))

        def should_stop(self) -> bool:
            return len(self.told) > self.stop_at

    request = LevelingPreview(measurement_run_id=run.run_id)
    controls = _Controls(99)
    assert preview_leveling(run.operations, request, controls)["ready_count"] == 4
    assert controls.told == [(0, 4), (1, 4), (2, 4), (3, 4), (4, 4)]
    stopped = preview_leveling(run.operations, request, _Controls(1))
    assert stopped == {"stopped": True, "ready_count": 0, "confirmation_id": None}


def test_a_running_measurement_lists_its_first_readings(library: Any) -> None:
    run = _Run(*library)
    for number in range(1, 5):
        run.track(f"0{number} Song.flac", -12.0)
    review = run.finish()
    found = review.live(LevelingChoice(), offset=1, limit=2)
    assert [item.source.name for item in found.items] == ["02 Song.flac", "03 Song.flac"]
    assert found.items[0].track_gain_db == -6.0


def test_small_preview_reads_only_chosen_histograms(library: Any, monkeypatch: Any) -> None:
    run = _Run(*library)
    selected = run.track("One.flac", -12.0)
    run.track("Two.flac", -14.0)
    review = run.finish()
    chosen = {str(selected): change_key(_gains(review)[selected.name])}
    read = []
    original = MeasuredLevel.model_validate_json

    def observe(document: str) -> MeasuredLevel:
        row = original(document)
        if row.loudness and row.loudness.blocks:
            read.append(row.source)
        return row

    monkeypatch.setattr(MeasuredLevel, "model_validate_json", observe)
    assert run.preview(chosen=chosen)["ready_count"] == 1
    assert read == [selected]
    read.clear()
    review.refresh()
    assert len(_gains(review)) == 2
    assert len(read) == 2
    assert not any(row.loudness and row.loudness.blocks for row in review.known())


def test_old_measurement_still_contributes_to_the_chart(library: Any) -> None:
    run = _Run(*library)
    run.track("Early.flac", -14.0, before_0910=True)
    review = run.finish()
    review.rows(LevelingChoice())
    assert review.levels() == pytest.approx([-14.0])


def test_library_lookups_batch_even_a_large_selection(monkeypatch: Any, library: Any) -> None:
    run = _Run(*library)
    run.track("Solo.flac", -14.0)
    review = run.finish()
    from sqlalchemy.orm import Session

    original = Session.execute
    groups = []

    def observe(self: Any, stmt: Any, params: Any, *args: Any, **kwargs: Any) -> Any:
        if "JOIN inventory_records" in str(stmt):
            groups.append(len(json.loads(params["keys"])))
        return original(self, stmt, params, *args, **kwargs)

    monkeypatch.setattr(Session, "execute", observe)
    review.known([str(i) for i in range(520)])
    assert groups == [256, 256, 8]
