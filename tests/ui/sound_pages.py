"""Test helpers: the Sound workshop against a made-up service (0.9.11).

``RealSound`` is the automation service with synthetic songs. ``real_sound`` has a made-up sound
engine, which can fail on command; ``whole_sound`` has the real one, and writes and undoes.

``FakeSound`` answers everything itself, for what a test can't make the service do on command: a
check that stops halfway, 10,000 songs, a lost answer. ``test_v0911_sound_service.py`` compares
its documents with the service's.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from pathlib import Path, PureWindowsPath
from threading import Event
from types import SimpleNamespace
from typing import Any

import pytest
from tests.sound_fixtures import FakeSoundEngine, write_tone
from tests.ui.measuring_pages import FakeRuns, settle

from beatneat.application.sound_readings import Silence
from beatneat.application.sound_samples import TypicalSong, Why
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.automation import sound_operations
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.domain.edge_silence import EdgeQuiet
from beatneat.domain.sound_chain import (
    SoundChain,
    SoundPage,
    StepKind,
    from_document,
    sound_mark,
)
from beatneat.domain.sound_plan import (
    SampleRange,
    SoundCancelled,
    SoundEngineError,
    SoundMeasure,
)
from beatneat.domain.sound_sample import KnownSong, SoundSample
from beatneat.ui import measuring_page
from beatneat.ui.measuring_page import MeasuringPage
from beatneat.ui.sound_steps import SoundSteps
from beatneat.ui.sound_trim import SoundTrim
from beatneat.ui.sound_workshop import SoundLeveling, SoundWorkshop
from beatneat.ui.write_confirmation import WriteConfirmationSpec

PLAN = "library.sound.plan"
CHECK = "library.sound.check"
ROWS = "library.sound.rows"
PREVIEW = "library.sound.preview"
WRITE = "library.sound.execute"
UNDO = "library.sound.undo"
FOLDER = r"D:\Music\Mara Quill\Paper Moons"
STATES = ("ready", "copy", "unneeded", "held", "refused")
_FLAC = {"format": "FLAC", "lossless": True, "sample_rate_hz": 96_000, "bits": 24}
_MP3 = {"format": "MP3", "lossless": False, "bitrate_kbps": 320, "sample_rate_hz": 44_100}


def song(name: str, status: str = "ready", **more: Any) -> dict[str, Any]:
    """A row of ``library.sound.rows``. ``why`` is "changed" or "unreadable" for a refused song
    that got no answer."""

    path = rf"{FOLDER}\{name}"
    before = (_MP3 if name.endswith(".mp3") else _FLAC) | {
        "channels": 2,
        "seconds": 214.0,
        "size_bytes": 48_000_000,
        "loudness_lufs": -19.4,
        "true_peak_dbtp": -1.2,
        "range_lu": 9.1,
    }
    after = _MP3 | {
        "bitrate_kbps": 245,
        "channels": 2,
        "seconds": 209.5,
        "size_bytes": 8_400_000,
        "loudness_lufs": -14.0,
        "true_peak_dbtp": -1.0,
        "range_lu": None,
    }
    writes = status in {"ready", "copy"}
    return {
        "path": path,
        "target": rf"E:\Car\{PureWindowsPath(name).stem}.mp3" if writes else None,
        "status": status,
        "reason": None if writes else "The album isn't complete.",
        "tick": writes,
        "can_undo": writes,
        "change": f"plan of {name}" if writes else None,
        "mark": "changes" if status == "ready" else "keeps",
        "made_from_lossy": False,
        "steps": [
            {"step": "cut", "name": "Cut silence", "detail": "1.6 s at the start"},
            {"step": "loudness", "name": "Same loudness", "detail": "+5.4 dB"},
            {"step": "save", "name": "Save as", "detail": "MP3, about 245 kbps"},
        ]
        if status == "ready"
        else [],
        "left_out": [],
        "notes": [],
        "before": before,
        "after": (after if status == "ready" else before) if writes else None,
    } | more


def album() -> list[dict[str, Any]]:
    """One song in each state, and two that are ready."""

    return [
        song("01 Lantern Song.flac"),
        song("02 Tidewater.flac"),
        song("03 Shoreline.mp3", "copy"),
        song("04 Night Ferry.flac", "held"),
        song("05 Gull.flac", "refused", reason="The file could not be read.", why="unreadable"),
        song("06 Pier.mp3", "unneeded", reason="It is loud enough."),
    ]


class FakeSound(FakeRuns):
    """The service of the workshop."""

    # The page's questions to the journal are answered by the ``journal`` fixture.
    session_factory = None

    def __init__(self, songs: Sequence[dict[str, Any]] | None = None) -> None:
        self.songs = [dict(item) for item in (album() if songs is None else songs)]
        super().__init__(total=len(self.songs))
        # What the scope holds beside the listed songs, and what a check says of itself.
        self.away, self.gone = 0, 0
        self.stopped = False
        self.scope: dict[str, Any] = {}
        self.missing: list[str] = []
        self.blocked: str | None = None
        self.notice: str | None = None
        self.page = "steps"
        # {path: reason}: the preview leaves these out, and a write doesn't change those.
        self.left_out: dict[str, str] = {}
        self.fails: dict[str, str] = {}
        self.review: dict[str, Any] = {}
        self.written: dict[str, str] = {}
        self.recipes: list[dict[str, Any]] = []
        self.at_once |= {PREVIEW, WRITE}
        self.results |= {CHECK: self._checked, PREVIEW: self._preview, WRITE: self._write}
        self.answers |= {
            PLAN: self._plan,
            ROWS: self._rows,
            UNDO: self._undo,
            "library.sound.recipes": lambda _asked: {"recipes": [dict(r) for r in self.recipes]},
            "library.sound.recipes.save": self._save,
            "library.sound.recipes.delete": self._delete,
            "library.leveling.plan": lambda _asked: {
                "total": self.total,
                "potential_count": self.total,
                "notice": "",
            },
        }

    def _status(self, item: Mapping[str, Any]) -> str:
        return "unneeded" if item["path"] in self.written.values() else str(item["status"])

    def _counts(self) -> dict[str, int]:
        states = [self._status(item) for item in self.songs]
        return {state: states.count(state) for state in STATES}

    def _plan(self, _asked: dict[str, Any]) -> dict[str, Any]:
        return {
            "writer": "library.sound",
            "page": self.page,
            "mark": "changes",
            "total": self.total,
            "potential_count": self.total,
            "kinds": {".flac": self.total},
            "out_of_reach_count": self.away,
            "gone_count": self.gone,
            "missing_steps": self.missing,
            "too_many_channels_count": 0,
            "blocked": self.blocked,
            "notice": self.notice,
            "estimate": {"new_bytes": 42_000_000, "backup_bytes": 0, "free_bytes": 90_000_000_000},
            "pass_on": None,
        } | self.scope

    def _checked(self, asked: dict[str, Any]) -> dict[str, Any]:
        counts, why = self._counts(), [item.get("why") for item in self.songs]
        return {
            "writer": "library.sound",
            "mark": sound_mark(from_document(asked["request"]["chain"])).value,
            "total": self.total,
            "checked_count": len(self.songs),
            **{f"{state}_count": count for state, count in counts.items()},
            "unreadable_count": why.count("unreadable"),
            "source_changed_count": why.count("changed"),
            "out_of_reach_count": self.away,
            "gone_count": self.gone,
            "stopped": self.stopped,
        } | self.scope

    def _rows(self, asked: dict[str, Any]) -> dict[str, Any]:
        run = self.runs[asked["check_run_id"]]
        done = len(self.songs)
        if run["status"] not in {"completed", "cancelled"}:
            done = int(run["progress"]["done"])
        after = asked.get("after") or 0
        places = {item["path"]: place for place, item in enumerate(self.songs, 1)}
        found = [
            {**item, "status": self._status(item)}
            for item in self.songs[:done]
            if asked.get("status") in {None, self._status(item)}
        ]
        start = asked["offset"] + sum(places[item["path"]] <= after for item in found)
        items = found[start : start + asked["limit"]]
        return {
            "items": items,
            "next_after": places[items[-1]["path"]] if items else after,
            "total": len(found),
            "counts": self._counts(),
            "running": run["status"] == "running",
        }

    def _preview(self, asked: dict[str, Any]) -> dict[str, Any]:
        plans = {item["path"]: item["change"] for item in self.songs}
        chosen = {path: change for path, change in asked["chosen"].items() if plans[path] == change}
        ready = [path for path in chosen if path not in self.left_out]
        undo = [item["can_undo"] for item in self.songs if item["path"] in ready]
        self.confirmed = ready
        return {
            "confirmation_id": "confirm-1" if ready else None,
            "ready_count": len(ready),
            "left_out": {path: why for path, why in self.left_out.items() if path in chosen},
            "undo": "all" if all(undo) else "some" if any(undo) else "none",
            "estimate": {"new_bytes": 25_200_000, "backup_bytes": 0, "free_bytes": 90_000_000_000},
            "playlist_problems": [],
            "playlist_notes": [],
        } | self.review

    def _write(self, asked: dict[str, Any]) -> dict[str, Any]:
        assert asked["confirmation_id"] == "confirm-1"
        items = []
        for path in self.confirmed:
            known = next(item for item in self.songs if item["path"] == path)
            said = {"path": path, "scope": path, "target": known["target"]}
            if path in self.fails:
                items.append(said | {"state": "FAILED", "message": self.fails[path]})
                continue
            operation = f"op-{len(self.written) + 1}"
            self.written[operation] = path
            items.append(
                said
                | {
                    "state": "COMMITTED",
                    "operation_id": operation if known["can_undo"] else None,
                    "can_undo": known["can_undo"],
                    "message": "",
                }
            )
        return {"items": items, "stopped": False}

    def _undo(self, asked: dict[str, Any]) -> dict[str, Any]:
        items = []
        for operation in asked["operation_ids"]:
            path = self.written.pop(operation)
            items.append({"operation_id": operation, "path": path, "state": "UNDONE"})
        return {"items": items, "undone_count": len(items), "failed_count": 0, "stopped": False}

    def _save(self, asked: dict[str, Any]) -> dict[str, Any]:
        recipe = {"version": 1, "id": f"recipe-{len(self.recipes) + 1}"} | asked["recipe"]
        self.recipes = [item for item in self.recipes if item["id"] != recipe["id"]] + [recipe]
        return recipe

    def _delete(self, asked: dict[str, Any]) -> dict[str, Any]:
        self.recipes = [item for item in self.recipes if item["id"] != asked["recipe_id"]]
        return {}


class RealSound:
    """The automation service with a folder of synthetic songs. It notes what it was asked."""

    def __init__(
        self, service: AutomationService, folder: Path, engine: FakeSoundEngine | None = None
    ) -> None:
        self.service, self.folder = service, folder
        self.engine = engine or FakeSoundEngine()
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self.service, name)

    def song(self, name: str, level_db: float = -30, **shape: float) -> str:
        return str(write_tone(self.folder / name, 0.6, level_db=level_db, **shape))  # type: ignore[arg-type]

    def called(self, operation: str) -> list[dict[str, Any]]:
        return [arguments for name, arguments in self.calls if name == operation]

    def invoke(self, operation: str, arguments: Mapping[str, Any] | None = None) -> Any:
        self.calls.append((operation, dict(arguments or {})))
        return self.service.invoke(operation, dict(arguments or {}))

    def submit_operation_run(
        self, operation: str, arguments: Mapping[str, Any] | None = None, *, transport: str = ""
    ) -> dict[str, Any]:
        self.calls.append((operation, dict(arguments or {})))
        return self.service.submit_operation_run(
            operation, dict(arguments or {}), transport=transport
        )


@pytest.fixture
def real_sound(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[RealSound]:
    engine = FakeSoundEngine()
    monkeypatch.setattr(sound_operations, "sound_engine", lambda _settings: engine)
    monkeypatch.setattr(
        sound_operations,
        "read_silence",
        lambda _settings: lambda _path, _stop: Silence(EdgeQuiet(), EdgeQuiet(), -20, -20),
    )
    with _songs_folder(tmp_path) as (service, folder):
        yield RealSound(service, folder, engine)


@pytest.fixture
def whole_sound(tmp_path: Path) -> Iterator[RealSound]:
    """With the real sound engine as well: songs are really written, and put back."""

    if not FfmpegCodec().availability().available:
        pytest.skip("ffmpeg and ffprobe are required for the real sound engine")
    with _songs_folder(tmp_path) as (service, folder):
        yield RealSound(service, folder)


class FakeRoom:
    """Makes the samples of the workshop's page at once, or when ``hold`` is set."""

    def __init__(self, folder: Path = Path()) -> None:
        self.folder = folder
        self.asked: list[tuple[str, str, float | None]] = []
        self.stopped: list[str] = []
        self.fails = ""
        self.closed = False
        self.hold = Event()
        self.hold.set()
        self.songs = (
            TypicalSong(self.song(Path(r"D:\Music\Lantern.flac")), Why.LOUDEST),
            TypicalSong(KnownSong(Path(r"D:\Music\Gull.flac"), "Salt & Rain"), Why.QUIETEST),
        )

    def typical(self, check_run_id: str, chain: Any, *, leave_out: Any = ()) -> Any:
        del check_run_id, chain
        return tuple(song for song in self.songs if song.song.path not in set(leave_out))

    def song(self, path: Path) -> KnownSong:
        return KnownSong(path, f"Song {PureWindowsPath(path).stem}", "Mara Quill", seconds=240.0)

    def sample(
        self, check_run_id: str, path: Path, *, at: float | None = None, is_cancelled: Any = None
    ) -> SoundSample:
        self.asked.append((check_run_id, str(path), at))
        while not self.hold.wait(0.01):
            if is_cancelled is not None and is_cancelled():
                self.stopped.append(PureWindowsPath(path).name)
                raise SoundCancelled("Stopped.")
        if self.fails:
            raise SoundEngineError(self.fails)
        made = self.folder / f"{len(self.asked)}.sample.wav"
        made.write_bytes(b"sample")
        measure = SoundMeasure(((-20_000, 100),), 0.5, 6.0)
        return SoundSample(
            made, SampleRange(0, 30 * 44_100), 44_100, 30.0, measure, measure, 0.0, -40.0
        )

    def close(self) -> None:
        self.closed = True


@contextmanager
def _songs_folder(tmp_path: Path) -> Iterator[tuple[AutomationService, Path]]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-sound-page")
    folder = seeded.media_directory / "Paper Moons"
    folder.mkdir()
    with closing(AutomationService.open(seeded.app_paths)) as service:
        yield service, folder


@pytest.fixture
def journal(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The page asks the journal after a write whose answer was lost. Here it says what the test
    puts in, and knows nothing at first."""

    kept = SimpleNamespace(files=(), writing=None, undone=set(), in_doubt=set())
    answers: dict[str, Callable[..., Any]] = {
        "written_files": lambda *_asked, **_more: kept.files,
        "writing_run": lambda *_asked, **_more: kept.writing,
        "is_undone": lambda _session, operation, *_more: operation in kept.undone,
        "is_in_doubt": lambda _session, operation, *_more: operation in kept.in_doubt,
    }
    for name, answer in answers.items():
        monkeypatch.setattr(measuring_page, name, answer)
    return kept


def show_steps(
    qtbot: Any, service: RealSound, chain: SoundChain, **options: Any
) -> tuple[SoundSteps, list[WriteConfirmationSpec]]:
    """The page with ``chain`` for the songs of the service, and what it asks before a write."""

    asked: list[WriteConfirmationSpec] = []

    def confirm(_parent: Any, spec: WriteConfirmationSpec) -> bool:
        asked.append(spec)
        return True

    page = steps_page(qtbot, service, confirm=confirm, **options)
    page.resize(1240, 900)
    page.show()
    page.open_selection((), UserSettings())
    page.tracks.folder.setText(str(service.folder))
    page.tracks.choose("folder")
    page.show_chain(chain, StepKind.SAVE, "")
    settle(qtbot, page)
    return page, asked


def check_folder(qtbot: Any, page: SoundSteps, service: RealSound) -> None:
    settle(qtbot, page)
    assert page.summary.check_button.isEnabled(), page.summary.note_label.text()
    before = len(service.called(CHECK))
    page.summary.check_button.click()
    settle(qtbot, page, lambda: len(service.called(CHECK)) > before and page.has_readings)


def chip_counts(page: SoundSteps) -> dict[str, int | None]:
    return {chip.value: page.group_chips.count(chip.value) for chip in page.group_chips.chips}


def steps_page(qtbot: Any, service: FakeSound | RealSound, **options: Any) -> SoundSteps:
    page = SoundSteps(lambda: service, **options)  # type: ignore[arg-type, return-value]
    qtbot.addWidget(page, before_close_func=lambda _page: page.shutdown())
    return page


def workshop(
    qtbot: Any,
    service: FakeSound | RealSound,
    *,
    kinds: Sequence[SoundPage] = (SoundPage.STEPS, SoundPage.LEVELING),
    names: Sequence[str] = (),
    says_yes: bool = True,
    **options: Any,
) -> SoundWorkshop:
    """The workshop with its pages in a window of its own. ``shop.shown`` lists what it brought
    to the front, ``shop.questions`` what it asked."""

    from PySide6.QtWidgets import QStackedWidget

    questions: list[WriteConfirmationSpec] = []
    shown: list[MeasuringPage] = []
    asked = list(names)

    def confirm(_parent: Any, spec: WriteConfirmationSpec) -> bool:
        questions.append(spec)
        return says_yes

    def build(kind: Any) -> Callable[[], MeasuringPage]:
        return lambda: kind(lambda: service, confirm=confirm, **options)

    built = {
        SoundPage.STEPS: build(SoundSteps),
        SoundPage.LEVELING: build(SoundLeveling),
        SoundPage.TRIM: build(SoundTrim),
    }
    window = QStackedWidget()

    def close(_window: Any) -> None:
        shop.shutdown()
        for page in shop.pages.values():
            page.shutdown()

    qtbot.addWidget(window, before_close_func=close)
    window.resize(1240, 900)

    def show(page: MeasuringPage) -> None:
        shown.append(page)
        if window.indexOf(page) < 0:
            window.addWidget(page)
        window.setCurrentWidget(page)
        window.show()

    shop = SoundWorkshop(
        window,
        {kind: built[kind] for kind in kinds},
        show,
        lambda: service,  # type: ignore[arg-type, return-value]
        ask_name=lambda _parent, _suggestion: asked.pop(0) if asked else "",
        confirm=confirm,
    )
    shop.window, shop.shown, shop.questions = window, shown, questions  # type: ignore[attr-defined]
    return shop


def open_shop(qtbot: Any, shop: SoundWorkshop, paths: Sequence[Path] = (), **more: Any) -> None:
    shop.open_selection(paths, UserSettings(), **more)
    rest(qtbot, shop)


def rest(qtbot: Any, shop: SoundWorkshop, check: Callable[[], bool] = lambda: True) -> None:
    """Wait until the workshop and its page ask nothing any more."""

    qtbot.waitUntil(lambda: not shop._runner.busy, timeout=30_000)
    settle(qtbot, shop.page, check)


def check_songs(qtbot: Any, page: SoundSteps, service: FakeSound) -> None:
    """Click Check and let it read every song."""

    settle(qtbot, page)
    said = (page._problem, page._counted, page.stage, page.outcome.isVisible())
    assert page.summary.check_button.isEnabled(), said
    page.summary.check_button.click()
    settle(qtbot, page, lambda: page.stage == "measuring")
    service.advance(service.total)
    service.finish()
    settle(qtbot, page, lambda: page.stage == "review" and not page.run_line.isVisible())


__all__ = [
    "CHECK",
    "FOLDER",
    "PLAN",
    "PREVIEW",
    "ROWS",
    "UNDO",
    "WRITE",
    "FakeSound",
    "RealSound",
    "album",
    "check_songs",
    "journal",
    "open_shop",
    "real_sound",
    "rest",
    "song",
    "steps_page",
    "workshop",
]
