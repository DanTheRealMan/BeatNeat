"""0.9.11 proof: the new pages and calls with a Library of 300,000 songs.

Nothing may hold the window's thread for more than 0.25 s, and no call may need memory without
bounds. A heartbeat measures how long the window could not answer, also while another thread holds
Python's lock. The computer's own work can delay a heartbeat, so the best of three rounds counts.

The library is made up and built once. ``BEATNEAT_PROOF_LIBRARY`` names a folder that keeps it."""

from __future__ import annotations

import ctypes
import gc
import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QEventLoop, Qt, QThread, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLineEdit
from sqlalchemy import event, text
from tests.performance import analytics_scale_library as scale

from beatneat.application.playlist_index import playlist_index_for
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.library import InventoryFilter
from beatneat.domain.scope import ScanRoot
from beatneat.domain.sound_chain import from_document, to_document
from beatneat.ui import local_lookups, local_suggestions, thread_lifetime
from beatneat.ui.app import GUI_SWITCH_INTERVAL_SECONDS
from beatneat.ui.gui_thread_priority import (
    collections_in_the_event_loop,
    freeze_start_up_objects,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

pytestmark = pytest.mark.performance
SONGS = 300_000
LONG_LIST = 100_000
LONGEST = 0.25
MOST_MEMORY = 1_000_000_000
ROUNDS = 3
AMOUNTS = {
    "tracks": SONGS,
    "fingerprints": 276_000,
    "file_events": 120_000,
    "artwork_events": 60_000,
    "rename_events": 4_000,
    "recovery_events": 10_000,
    "workflow_events": 5_000,
    # No page and no call here reads these.
    "lookup_jobs": 600,
    "lookup_attempts": 600,
    "cache_entries": 200,
    "reviewer_decisions": 50_000,
}


# ---- the library -------------------------------------------------------------------------------
def _build(base: Path) -> None:
    paths = AppPaths.from_base(base)
    paths.database_path.parent.mkdir(parents=True, exist_ok=True)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(scale, "counts", lambda _scale: dict(AMOUNTS))
        patch.setattr(scale, "_insert", _with_real_states(scale._insert))
        patch.setattr(scale, "_tracks", _indexes_afterwards(scale._tracks))
        patch.setattr(scale, "_snapshots", lambda *_figures: None)
        engine = scale.build_library(
            paths.database_path, scale=1.0, clock=datetime(2026, 12, 1, tzinfo=UTC)
        )
    first, second = scale.library_roots(paths.database_path.parent)
    second.mkdir(parents=True, exist_ok=True)
    first.mkdir(exist_ok=True)
    with engine.connect() as connection:
        songs = [row[0] for row in connection.execute(text("SELECT path FROM inventory_records"))]
    engine.dispose()
    for number in range(200):
        _playlist(first / f"Evening {number:03}.m3u8", songs[number::1_500])
    _playlist(first / "Everything.m3u8", songs[:LONG_LIST])
    _playlist(first / "Half.m3u8", songs[: LONG_LIST // 2])
    (base / "built").write_text("whole", encoding="utf-8")


def _with_real_states(insert: Callable[..., Any]) -> Callable[..., Any]:
    """The made-up library was only read by figures so far; the pages read its songs whole."""

    real = {"succeeded": "completed", "applied": "approved"}

    def write(connection: Any, statement: str, rows: Iterable[tuple[Any, ...]]) -> Any:
        if statement.startswith("INSERT INTO inventory_records "):
            rows = (
                tuple(real.get(value, value) if isinstance(value, str) else value for value in row)
                for row in rows
            )
        return insert(connection, statement, rows)

    return write


def _indexes_afterwards(tracks: Callable[..., Any]) -> Callable[..., Any]:
    """All songs first and their indexes once, not 21 indexes again for each song."""

    def write(connection: Any, *rest: Any) -> Any:
        indexes = connection.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL "
            "AND tbl_name = 'inventory_records'"
        ).fetchall()
        for name, _statement in indexes:
            connection.execute(f'DROP INDEX "{name}"')
        answer = tracks(connection, *rest)
        for _name, statement in indexes:
            connection.execute(statement)
        return answer

    return write


def _playlist(path: Path, songs: Sequence[str]) -> None:
    # From the playlist's own folder: BeatNeat reads playlist files of up to 8 MB.
    names = (os.path.relpath(song, path.parent) for song in songs)
    path.write_text("#EXTM3U\n" + "\n".join(names) + "\n", encoding="utf-8")


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> Path:
    kept = os.environ.get("BEATNEAT_PROOF_LIBRARY")
    folder = Path(kept) if kept else tmp_path_factory.mktemp("proof")
    if not (folder / "built").is_file():
        _build(folder)
    return folder


@pytest.fixture
def service(base: Path) -> Iterator[AutomationService]:
    with closing(AutomationService.open(AppPaths.from_base(base))) as opened:
        (base / "recovery").mkdir(exist_ok=True)
        opened.update_settings({"backup_directory": str(base / "recovery")})
        yield opened


@pytest.fixture(autouse=True)
def _as_the_desktop(qapp: Any) -> Iterator[None]:
    """The desktop's own hand-over of Python's lock, and its own times to collect garbage."""

    before = sys.getswitchinterval()
    sys.setswitchinterval(GUI_SWITCH_INTERVAL_SECONDS)
    with collections_in_the_event_loop(qapp):
        yield
    sys.setswitchinterval(before)


# ---- the meters --------------------------------------------------------------------------------
class _Counters(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_uint32),
        ("faults", ctypes.c_uint32),
        *((name, ctypes.c_size_t) for name in ("peak", "now", "a", "b", "c", "d", "e", "f")),
    ]


def _memory() -> int:
    if sys.platform != "win32":
        pages = Path("/proc/self/statm").read_text(encoding="ascii").split()[1]
        return int(pages) * os.sysconf("SC_PAGE_SIZE")
    counters = _Counters(cb=ctypes.sizeof(_Counters))
    kernel = ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    read = kernel.K32GetProcessMemoryInfo
    read.argtypes = (ctypes.c_void_p, ctypes.POINTER(_Counters), ctypes.c_uint32)
    assert read(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb)
    return int(counters.now)


class Beats:
    """A timer on the window's thread. Its longest pause is how long the window stood still.
    ``hardest`` is the most that thread itself worked in one pause: other programs on a busy PC
    make a pause longer, but not that."""

    def __init__(self) -> None:
        self.times: list[float] = []
        self.worked: list[float] = []
        self.timer = QTimer(interval=5)
        self.timer.timeout.connect(self.beat)

    def beat(self) -> None:
        self.times.append(time.perf_counter())
        self.worked.append(time.thread_time())

    def __enter__(self) -> Beats:
        self.beat()
        self.timer.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.timer.stop()
        self.beat()

    @property
    def longest(self) -> float:
        return max(later - earlier for earlier, later in pairwise(self.times))

    @property
    def hardest(self) -> float:
        return max(later - earlier for earlier, later in pairwise(self.worked))


@contextmanager
def in_use(window: MainWindow) -> Iterator[None]:
    """A person opens a page with the mouse or a key, and goes on. After five seconds without
    either, the desktop does its full clean-up. On a slow computer that fell into the opening."""

    def key() -> None:
        QTest.keyClick(window.windowHandle(), Qt.Key.Key_Shift)

    key()
    timer = QTimer(interval=2_500)
    timer.timeout.connect(key)
    timer.start()
    try:
        yield
    finally:
        timer.stop()


def _turns(milliseconds: int) -> None:
    """The window's own event loop for a while. ``QTest.qWait`` keeps Python's lock while it
    sleeps, so a worker beside it stands still: 900 rows of a query in 6 s, not 300,000."""

    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


def _beside(work: Callable[[], Any]) -> tuple[float, int, float, Any]:
    """Do it on a worker while the window's thread only wants its turns. The longest wait for a
    turn, the memory it took, the time, and the answer."""

    answer: list[Any] = []

    def run() -> None:
        try:
            answer.append(work())
        except Exception as exc:
            answer.append(exc)

    gc.collect()
    before = most = _memory()
    worker = threading.Thread(target=run)
    began = time.perf_counter()
    with Beats() as beats:
        worker.start()
        while worker.is_alive():
            _turns(20)
            most = max(most, _memory())
    if isinstance(answer[0], Exception):
        raise answer[0]
    return beats.longest, most - before, time.perf_counter() - began, answer[0]


def _measured(name: str, work: Callable[[], Any]) -> Any:
    """The answer, once one round leaves the window its turns: other programs on a busy PC can
    hold up a round, but not every one. Each round's figures are printed as it ends."""

    waits = []
    for _round in range(ROUNDS):
        worked = time.process_time()
        wait, grew, took, answer = _beside(work)
        worked = time.process_time() - worked
        figures = f"{wait:.3f} s waited, {grew >> 20} MB, {took:.1f} s, {worked:.1f} s of work"
        print(f"{name}: {figures}", flush=True)
        assert grew < MOST_MEMORY, figures
        waits.append(wait)
        if wait < LONGEST:
            return answer
    raise AssertionError(waits)


# ---- the calls ---------------------------------------------------------------------------------
LOUD = {"steps": [{"step": "loudness", "target_lufs": -18}, {"step": "limiter"}]}


def _sound_plan(service: AutomationService, _base: Path) -> None:
    chain = to_document(from_document(LOUD))
    found = service.invoke(
        "library.sound.plan", {"request": {"scope": {"library": True}, "chain": chain}}
    )
    assert found["total"] > SONGS * 0.9, found


def _find_lists(service: AutomationService, base: Path) -> None:
    """What BeatNeat does by itself after its start: read which playlist files there are."""

    first, _second = scale.library_roots(AppPaths.from_base(base).database_path.parent)
    playlist_index_for(service.session_factory).refresh([ScanRoot(first)])


def _lists(service: AutomationService, base: Path) -> None:
    found = service.invoke("library.playlists.list", {})
    if len(found["playlists"]) != 202:
        # Nobody looked for them yet in a library that was just built.
        _find_lists(service, base)
        found = service.invoke("library.playlists.list", {})
    assert len(found["playlists"]) == 202, found["problems"]


def _file(base: Path, name: str) -> str:
    first, _second = scale.library_roots(AppPaths.from_base(base).database_path.parent)
    return f"file:{first / name}"


def _read_list(service: AutomationService, base: Path) -> None:
    asked = {
        "playlist": _file(base, "Everything.m3u8"),
        "limit": 10_000,
        "offset": LONG_LIST - 10_000,
    }
    assert len(service.invoke("library.playlists.read", asked)["entries"]) == 10_000


def _arrange(service: AutomationService, base: Path) -> None:
    # Three rounds with 100,000 songs don't fit into the time that a test has.
    half = {"playlist": _file(base, "Half.m3u8")}
    asked = {"playlists": [half], "shuffle": True, "spread": True, "seed": 7}
    (shown,) = service.invoke("library.playlists.arrange.preview", asked)["playlists"]
    assert shown["confirmation_id"], {name: str(what)[:200] for name, what in shown.items()}


def _try_rules(service: AutomationService, _base: Path) -> None:
    records = list(range(1, 24 * 9_001, 9_001))
    found = service.invoke("settings.try_rules", {"record_ids": records, "changes": {}})
    assert len(found["tracks"]) == 24


def _activity(service: AutomationService, _base: Path) -> None:
    assert service.invoke("history.activity", {"filter": "tools"})["entries"] is not None


CALLS = {
    "sound plan": _sound_plan,
    "find playlists": _find_lists,
    "playlists": _lists,
    "long playlist": _read_list,
    "arrange": _arrange,
    "try rules": _try_rules,
    "activity": _activity,
}


def test_the_made_up_library_is_whole(base: Path, tmp_path: Path) -> None:
    """The first test, because writing 300,000 songs takes most of the time that a test has."""

    indexes = text(
        "SELECT name, sql FROM sqlite_master WHERE type = 'index' "
        "AND tbl_name = 'inventory_records' ORDER BY name"
    )
    fresh, large = (
        create_database(path)
        for path in (tmp_path / "fresh.sqlite3", AppPaths.from_base(base).database_path)
    )
    try:
        with fresh.connect() as made, large.connect() as kept:
            assert kept.execute(indexes).all() == made.execute(indexes).all()
            assert kept.scalar(text("SELECT count(*) FROM inventory_records")) == SONGS
            states = "SELECT DISTINCT provider_lookup_state, review_state FROM inventory_records"
            known = {value for row in kept.execute(text(states)) for value in row}
            assert not known & {"succeeded", "applied"}, known
    finally:
        fresh.dispose()
        large.dispose()
    first, _second = scale.library_roots(AppPaths.from_base(base).database_path.parent)
    assert len(list(first.glob("*.m3u8"))) == 202


@pytest.mark.parametrize("name", CALLS)
def test_a_new_call_leaves_the_window_its_turns_and_the_memory_bounded(
    service: AutomationService, base: Path, name: str
) -> None:
    _measured(name, lambda: CALLS[name](service, base))


KINDS = ("folder", "artist", "album", "rule:title", "rule:album")
FIELDS = ("genre", "search", "album", "path", "artist")


@pytest.mark.parametrize("kind", KINDS)
def test_the_names_of_a_large_library_are_offered_without_a_freeze(base: Path, kind: str) -> None:
    engine = create_database(AppPaths.from_base(base).database_path)
    factory = create_session_factory(engine)
    try:
        index = _measured(kind, lambda: local_lookups.read_index(factory, kind, ""))
        typed = []
        for field in index.fields:
            for words in ("1", "no such name", "title 29999"):
                # The page looks this up at every key, on the window's thread.
                began = time.perf_counter()
                index.matches(field, words)
                typed.append(time.perf_counter() - began)
    finally:
        engine.dispose()
    assert max(typed) < LONGEST, typed


@pytest.mark.parametrize("field", FIELDS)
def test_the_suggestions_of_a_large_library_leave_the_window_its_turns(
    base: Path, field: str
) -> None:
    engine = create_database(AppPaths.from_base(base).database_path)
    factory = create_session_factory(engine)

    def read() -> None:
        index = local_suggestions._read_index(factory, InventoryFilter(), field, threading.Event())
        for words in ("1", "no such name", "title 29999"):
            local_suggestions.results(index, field, words, "", ("a", "b", "c", "d"))

    try:
        _measured(field, read)
    finally:
        engine.dispose()


# ---- the window --------------------------------------------------------------------------------
def _loaded_ahead(window: MainWindow) -> None:
    """Wait until the window has loaded the code of its pages, which it does in short turns right
    after the start. A fixed wait measured another state on a slow computer: the rest of that work
    came on top of the first opening."""

    pages = window.lazy_pages
    until = time.monotonic() + 60
    while pages._load_timer is None or pages._load_timer.isActive():
        assert time.monotonic() < until, pages._to_load
        _turns(50)


def _reads_ended(window: MainWindow) -> bool:
    return not thread_lifetime.running_detached_threads() and not any(
        thread.isRunning() for thread in window.findChildren(QThread)
    )


@pytest.fixture
def window(base: Path, qtbot: Any) -> Iterator[MainWindow]:
    engine = create_database(AppPaths.from_base(base).database_path)
    made = MainWindow(
        create_session_factory(engine), user_settings=UserSettings(), defer_startup_work=True
    )
    made.resize(1280, 860)
    made.show()
    qtbot.waitExposed(made)
    # As the program does when its window stands: no later clean-up walks what the start made.
    freeze_start_up_objects()
    _turns(1_000)
    _loaded_ahead(made)
    try:
        yield made
    finally:
        made.close()
        # A page can still read on a thread of its own. Python's end with such a thread is a crash.
        qtbot.waitUntil(lambda: _reads_ended(made), timeout=60_000)
        made.deleteLater()
        _turns(200)
        gc.unfreeze()
        engine.dispose()


@pytest.fixture
def slow_reads(window: MainWindow) -> Iterator[list[tuple[float, str]]]:
    """Reads of the database on the window's own thread, and how long they took."""

    found: list[tuple[float, str]] = []
    engine = window._session_factory.kw["bind"]
    here = threading.get_ident()
    began: list[float] = []

    def before(*_how: Any) -> None:
        if threading.get_ident() == here:
            began.append(time.perf_counter())

    def after(_connection: Any, _cursor: Any, statement: str, *_how: Any) -> None:
        if threading.get_ident() == here and began:
            found.append((time.perf_counter() - began.pop(), statement[:300]))

    event.listen(engine, "before_cursor_execute", before)
    event.listen(engine, "after_cursor_execute", after)
    yield found
    event.remove(engine, "before_cursor_execute", before)
    event.remove(engine, "after_cursor_execute", after)


def _tool(key: str) -> Callable[[MainWindow], None]:
    def show(window: MainWindow) -> None:
        window.navigation.setCurrentRow(Workspace.TOOLS)
        window.tools_wiring.open_tool(key)

    return show


def _page(row: Workspace) -> Callable[[MainWindow], None]:
    return lambda window: window.navigation.setCurrentRow(row)


def _types(window: MainWindow) -> None:
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    _turns(500)
    box: QLineEdit = window.library_page.inventory_search_box
    box.setFocus()
    for letter in "artist 001":
        QTest.keyClicks(box, letter)
        _turns(30)


PAGES = {
    "tools": _page(Workspace.TOOLS),
    "settings": _page(Workspace.SETTINGS),
    "playlists": _tool("playlists"),
    "sound workshop": _tool("sound_workshop"),
    "library search": _types,
}


# The program's own look and its workers are missing in the tests below. So they passed while
# Tools stood still for up to 0.65 s on a person's screen.
@pytest.mark.no_cover
# Three programs start one after the other: 130 s on a public computer, more on a busy one.
@pytest.mark.timeout(480)
@pytest.mark.parametrize("name", ["tools", "activity again"])
def test_a_page_opens_without_a_freeze_as_the_program_shows_it(
    base: Path, tmp_path: Path, name: str
) -> None:
    """Each round is one opening in a process of its own. The computer's own work can delay one,
    so the best of three rounds counts. The window's own work has to fit in each.

    ``counted`` is the longest stop without the time that, on Linux, the test's own workers and
    other programs took from the window (``what_counts`` in ``first_opening.py``)."""

    answers = tmp_path / "figures.json"
    asked = {
        **{key: value for key, value in os.environ.items() if not key.startswith("COVERAGE_")},
        "BEATNEAT_PROOF_LIBRARY": str(base),
        "BEATNEAT_PROOF_OPENING": name,
        "BEATNEAT_PROOF_FIGURES": str(answers),
    }
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    command += [f"--basetemp={tmp_path / 'own'}", str(Path(__file__).with_name("first_opening.py"))]
    counted = []
    for _round in range(ROUNDS):
        answers.unlink(missing_ok=True)
        # Inside this process pytest would open every page in the same one.
        ended = subprocess.run(
            command, env=asked, capture_output=True, text=True, encoding="utf-8", check=False
        )
        assert ended.returncode == 0 and answers.is_file(), ended.stdout[-4_000:]
        found = json.loads(answers.read_text(encoding="utf-8"))
        print(name, found, flush=True)
        assert found["rules"] > 1_000, "without the look of the program"
        assert not found["slow"] or found["slow"][0][0] < LONGEST, found
        assert found["hardest"] < LONGEST, found
        counted.append(found["counted"])
    assert min(counted) < LONGEST, counted


# Without the coverage recorder: nobody's window runs with it, and it took up to four fifths of the
# measured time. Other tests open the same pages with it.
@pytest.mark.no_cover
@pytest.mark.parametrize("name", PAGES)
def test_a_new_page_opens_without_a_freeze(
    window: MainWindow, slow_reads: list[tuple[float, str]], name: str
) -> None:
    """The first opening is the one a person waits for: it also loads the page's own parts."""

    longest, hardest = [], []
    for _round in range(ROUNDS):
        window.navigation.setCurrentRow(Workspace.HOME)
        _turns(500)
        with in_use(window), Beats() as beats:
            PAGES[name](window)
            beats.beat()
            _turns(4_000)
        longest.append(round(beats.longest, 3))
        hardest.append(round(beats.hardest, 3))
    slow = sorted(slow_reads, reverse=True)[:3]
    print(name, longest, hardest, slow)
    assert not slow or slow[0][0] < LONGEST, slow
    assert min(longest) < LONGEST, longest
    assert hardest[0] < LONGEST, (hardest, longest)
