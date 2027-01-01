"""Parallel work: worker processes for per-item Python work, lanes for waiting work (0.8.35, QD).

Python runs one thread at a time per process (the interpreter lock). Threads overlap only while
they wait: a read from the network share, a network request, a SQLite step. Work that runs
Python per item (parsing tags, decoding and hashing a picture, matching and scoring) uses one
core however many threads run it, and while it runs, the desktop's window and the automation
server's event loop wait for the lock between their own steps. Here such work runs in worker
processes:

* :class:`WorkerPool` (one shared pool, :data:`SHARED_POOL`): spawned processes, created on first
  use and kept for five idle minutes (each process imports the code it runs once), at
  below-normal priority (Windows' priority class; ``nice`` elsewhere), so the window, the server
  and other programs come first. :func:`shutdown_worker_pool` ends them (the desktop when its
  window closes, the automation servers when they stop, and at exit in any case).
* :func:`ordered_map` hands items to the pool in chunks (pickling a chunk costs less than one
  item at a time), with a bounded number in flight, and yields the results in the items'
  order: an item's exception is raised when its turn comes, exactly as the loop
  ``for item in items: yield function(item)`` would, and so does every result. If a worker dies,
  unfinished chunks get one more try in a fresh pool. After a second loss the unresolved
  chunks run in a private worker that splits lost chunks. With one process, very few items or
  a pool that cannot start in the first place, the caller works the items.
  ``function`` must be a module-level function (or a ``functools.partial`` of one)
  and the items and results plain picklable values.
* Thread lanes for waiting work stay :func:`beatneat.application.batch_reads.ordered_reads`;
  :func:`read_lanes` is how many reads of the network share run at once.

Worker counts come from two machine-local settings: ``worker_processes`` (0, the default:
automatic, the physical cores minus two, fewer when free memory is short: each worker imports the
application's code) and ``nas_read_lanes`` (how many files are read from the share at once; the
default is the measured knee of a gigabit share). Work that reads files in worker processes runs
``min(worker processes, read lanes)`` of them.

Writes never run here: workers compute, and the caller writes their results through the one
writer, in batched transactions.
"""

from __future__ import annotations

import atexit
import contextlib
import importlib
import logging
import math
import multiprocessing
import os
import pickle  # nosec B403: only round-trips this process's own objects (no outside data)
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Generator, Iterator, Sequence
from concurrent import futures
from concurrent.futures import Future
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Any, Final

from beatneat.application.batch_reads import ordered_reads
from beatneat.environment_names import environment_value
from beatneat.installation_guard import initialize_package_worker, worker_installation
from beatneat.media_reads import _READS, DEFAULT_READ_LANES, read_slot, submit_read
from beatneat.process_role import in_multiprocessing_child as in_multiprocessing_child

_LOGGER = logging.getLogger(__name__)

# ``worker_processes`` 0: automatic.
AUTOMATIC: Final = 0
MAX_WORKER_PROCESSES: Final = 32
# The physical cores left to the window, the server, SQLite and the rest of the computer.
RESERVED_CORES: Final = 2
# What one worker process costs once it imported the code it runs (measured on Windows: 60-120 MB
# for the tag readers, more while a large picture is decoded), with room to spare; at most half
# of the free memory goes to workers.
WORKER_MEMORY_BYTES: Final = 256 * 1024 * 1024
MEMORY_SHARE: Final = 0.5
# ``nas_read_lanes`` default and bound: reads of the network share at once.
MAX_READ_LANES: Final = 32
# Fewer items than this are worked in this process: starting or waking workers costs more.
MINIMUM_ITEMS: Final = 16
IDLE_SECONDS: Final = 5 * 60
MAX_CHUNK: Final = 256
# 0.8.64 review (T1013c): how often ``ordered_map`` looks at ``should_stop`` while it waits for a
# chunk a worker is working.
STOP_POLL_SECONDS: Final = 0.2
WORKER_LOST: Final = "BeatNeat's helper process stopped while reading this file"
_RESTART_FAILED: Final = "BeatNeat couldn't restart its helper process. Try again."
_BELOW_NORMAL_PRIORITY_CLASS: Final = 0x00004000
_NICE_INCREMENT: Final = 10
WORKER_ENVIRONMENT: Final = "BEATNEAT_WORKER_PROCESS"
# An upper bound on every count, for hosts that run several copies at once (the test suite).
CAP_ENVIRONMENT: Final = "BEATNEAT_WORKER_PROCESSES_CAP"
# Compared at run time (a plain variable: the type checker does not narrow it per platform).
_PLATFORM: str = sys.platform


# -- the machine ---------------------------------------------------------------------------------


def physical_cores() -> int:
    """This computer's physical processor cores (logical processors on two-way SMT count once);
    the logical count halved when the topology cannot be read."""

    found: int | None = None
    with contextlib.suppress(OSError, ValueError, AttributeError):
        if _PLATFORM == "win32":
            found = _windows_physical_cores()
        elif _PLATFORM.startswith("linux"):
            found = _linux_physical_cores()
    logical = os.cpu_count() or 2
    if not found or found < 1:
        found = max(1, logical // 2)
    affinity = getattr(os, "sched_getaffinity", None)
    if affinity is not None:
        with contextlib.suppress(OSError):
            found = min(found, max(1, len(affinity(0))))
    return max(1, min(found, logical))


def _windows_physical_cores() -> int | None:
    import ctypes
    from ctypes import wintypes

    kernel32 = vars(ctypes)["WinDLL"]("kernel32", use_last_error=True)
    relation_processor_core = 0
    length = wintypes.DWORD(0)
    kernel32.GetLogicalProcessorInformationEx(relation_processor_core, None, ctypes.byref(length))
    if length.value == 0:
        return None
    buffer = ctypes.create_string_buffer(length.value)
    if not kernel32.GetLogicalProcessorInformationEx(
        relation_processor_core, buffer, ctypes.byref(length)
    ):
        return None
    cores = 0
    offset = 0
    raw = buffer.raw
    while offset + 8 <= length.value:
        relationship = int.from_bytes(raw[offset : offset + 4], "little")
        size = int.from_bytes(raw[offset + 4 : offset + 8], "little")
        if size <= 0:
            break
        if relationship == relation_processor_core:
            cores += 1
        offset += size
    return cores or None


def _linux_physical_cores() -> int | None:
    base = "/sys/devices/system/cpu"
    cores: set[tuple[str, str]] = set()
    for name in os.listdir(base):
        if not name.startswith("cpu") or not name[3:].isdigit():
            continue
        topology = os.path.join(base, name, "topology")
        try:
            with open(os.path.join(topology, "core_id"), encoding="ascii") as core:
                core_id = core.read().strip()
            with open(os.path.join(topology, "physical_package_id"), encoding="ascii") as package:
                package_id = package.read().strip()
        except OSError:
            continue
        cores.add((package_id, core_id))
    return len(cores) or None


def available_memory() -> int | None:
    """The physical memory free for programs now, in bytes (None when it cannot be read)."""

    with contextlib.suppress(OSError, ValueError, AttributeError):
        if _PLATFORM == "win32":
            return _windows_available_memory()
        if _PLATFORM.startswith("linux"):
            with open("/proc/meminfo", encoding="ascii") as meminfo:
                for line in meminfo:
                    if line.startswith("MemAvailable:"):
                        return int(line.split()[1]) * 1024
    return None


def _windows_available_memory() -> int | None:
    import ctypes
    from ctypes import wintypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("dwLength", wintypes.DWORD),
            ("dwMemoryLoad", wintypes.DWORD),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = MemoryStatus()
    status.dwLength = ctypes.sizeof(MemoryStatus)
    kernel32 = vars(ctypes)["WinDLL"]("kernel32", use_last_error=True)
    if not kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return int(status.ullAvailPhys)


def automatic_worker_processes(*, cores: int | None = None, memory: int | None = None) -> int:
    """``worker_processes`` automatic: the physical cores minus :data:`RESERVED_CORES`, at most
    as many as half the free memory holds (:data:`WORKER_MEMORY_BYTES` each), at least one."""

    found = physical_cores() if cores is None else cores
    count = found - RESERVED_CORES
    free = available_memory() if memory is None else memory
    if free is not None:
        count = min(count, int(free * MEMORY_SHARE) // WORKER_MEMORY_BYTES)
    return max(1, min(count, MAX_WORKER_PROCESSES))


def _count(value: object, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int | str):
        return default
    try:
        return int(value)
    except ValueError:
        return default


def worker_processes(setting: object = AUTOMATIC) -> int:
    """How many worker processes a computation may use: the ``worker_processes`` setting (an int,
    or the settings object), 0 meaning automatic; never more than
    ``BEATNEAT_WORKER_PROCESSES_CAP`` when that is set."""

    count = _count(getattr(setting, "worker_processes", setting), AUTOMATIC)
    if count <= AUTOMATIC:
        count = automatic_worker_processes()
    cap = _count(environment_value(CAP_ENVIRONMENT), 0)
    if cap > 0:
        count = min(count, cap)
    return max(1, min(count, MAX_WORKER_PROCESSES))


# 0.8.36 (part RC): the ``worker_processes`` setting this process was last given
# (``configure_worker_processes``: every load and save of the settings), for the reads that run
# deep inside an operation without the settings at hand (the journal and Review queue reads).
_configured = AUTOMATIC


def configure_worker_processes(setting: object) -> None:
    """Remember the ``worker_processes`` setting (an int, or the settings object)."""

    global _configured
    _configured = _count(getattr(setting, "worker_processes", setting), AUTOMATIC)
    _READS.configure(read_lanes(getattr(setting, "nas_read_lanes", DEFAULT_READ_LANES)))


def configured_worker_processes() -> int:
    """``worker_processes(...)`` of the setting this process was last given (automatic before
    any)."""

    return worker_processes(_configured)


def read_lanes(setting: object = DEFAULT_READ_LANES) -> int:
    """How many files are read from the network share at once: the ``nas_read_lanes`` setting
    (an int, or the settings object)."""

    count = _count(getattr(setting, "nas_read_lanes", setting), DEFAULT_READ_LANES)
    return max(1, min(count, MAX_READ_LANES))


def _submit_chunk[T, R](
    executor: ProcessPoolExecutor,
    function: Callable[[T], R],
    items: Sequence[T],
    shared_reads: bool,
    should_stop: Callable[[], bool] | None,
) -> Future[Any] | None:
    def send() -> Future[Any]:
        return executor.submit(_work_chunk, function, items)

    return submit_read(send, should_stop) if shared_reads else send()


def file_read_processes(settings: object) -> int:
    """Worker processes for work that reads one file per item: at most the read lanes."""

    return max(1, min(worker_processes(settings), read_lanes(settings)))


# -- the workers ---------------------------------------------------------------------------------


def _start_worker(below_normal: bool = True) -> None:
    """Each worker process: marked as a worker, ended when its parent ends, below-normal
    priority."""

    os.environ[WORKER_ENVIRONMENT] = "1"
    _end_with_parent()
    if not below_normal:
        return
    with contextlib.suppress(OSError, AttributeError, ValueError):
        if _PLATFORM == "win32":
            import ctypes
            from ctypes import wintypes

            kernel32 = vars(ctypes)["WinDLL"]("kernel32")
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            kernel32.SetPriorityClass.argtypes = (wintypes.HANDLE, wintypes.DWORD)
            kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), _BELOW_NORMAL_PRIORITY_CLASS)
        else:
            getattr(os, "nice")(_NICE_INCREMENT)  # noqa: B009 (not on Windows)


def _end_with_parent() -> None:
    """A worker ends as soon as the process that started it ends, even when that process was
    ended without shutting the pool down (killed, crashed): an idle worker otherwise waits for
    work forever. The parent's sentinel (a process handle on Windows) is waited on by a daemon
    thread."""

    parent = multiprocessing.parent_process()
    if parent is None:
        return

    def watch() -> None:
        with contextlib.suppress(Exception):
            parent.join()
        os._exit(0)

    threading.Thread(target=watch, name="mp3-cleaner-parent-watch", daemon=True).start()


def worker_priority_is_below_normal() -> bool:
    """Whether this process runs below normal priority (a worker's check, for the tests)."""

    if _PLATFORM == "win32":
        import ctypes
        from ctypes import wintypes

        kernel32 = vars(ctypes)["WinDLL"]("kernel32")
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.GetPriorityClass.argtypes = (wintypes.HANDLE,)
        kernel32.GetPriorityClass.restype = wintypes.DWORD
        return int(kernel32.GetPriorityClass(kernel32.GetCurrentProcess())) == (
            _BELOW_NORMAL_PRIORITY_CLASS
        )
    return int(getattr(os, "nice")(0)) > 0  # noqa: B009 (not on Windows)


def in_worker_process() -> bool:
    return environment_value(WORKER_ENVIRONMENT) == "1"


def _peak_memory() -> int:
    """This process's peak memory so far, in bytes (0 when unknown)."""

    with contextlib.suppress(OSError, ValueError, AttributeError, ImportError):
        if _PLATFORM == "win32":
            import ctypes
            from ctypes import wintypes

            class Counters(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = Counters()
            counters.cb = ctypes.sizeof(Counters)
            kernel32 = vars(ctypes)["WinDLL"]("kernel32")
            psapi = vars(ctypes)["WinDLL"]("psapi")
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = (
                wintypes.HANDLE,
                ctypes.POINTER(Counters),
                wintypes.DWORD,
            )
            if psapi.GetProcessMemoryInfo(
                kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb
            ):
                return int(counters.PeakWorkingSetSize)
            return 0
        resource = importlib.import_module("resource")
        return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) * 1024
    return 0


def _portable(error: BaseException) -> BaseException:
    """``error`` when it crosses a process boundary intact, else a RuntimeError naming it."""

    try:
        pickle.loads(pickle.dumps(error))  # nosec B301: bytes this line just made from our own error
    except Exception:
        return RuntimeError(f"{type(error).__name__}: {error}")
    return error


def _work_chunk(
    function: Callable[[Any], Any], chunk: Sequence[Any]
) -> tuple[list[tuple[bool, Any]], float, int, int]:
    """In a worker: each item's (True, result) or (False, exception), the CPU seconds the chunk
    took, the worker's peak memory and its process id."""

    started = time.process_time()
    outcomes: list[tuple[bool, Any]] = []
    for item in chunk:
        try:
            outcomes.append((True, function(item)))
        except Exception as error:
            outcomes.append((False, _portable(error)))
    return outcomes, time.process_time() - started, _peak_memory(), os.getpid()


@dataclass
class ParallelStats:
    """What a computation used (for operation results and measurements)."""

    processes: int = 0
    chunks: int = 0
    items_in_workers: int = 0
    items_here: int = 0
    worker_cpu_seconds: float = 0.0
    worker_peak_bytes: dict[int, int] = field(default_factory=dict)
    fallback: str | None = None

    def note_chunk(self, cpu: float, peak: int, pid: int, items: int) -> None:
        self.chunks += 1
        self.items_in_workers += items
        self.worker_cpu_seconds += cpu
        self.worker_peak_bytes[pid] = max(self.worker_peak_bytes.get(pid, 0), peak)

    def document(self) -> dict[str, Any]:
        return {
            "worker_processes": self.processes,
            "chunks": self.chunks,
            "items_in_workers": self.items_in_workers,
            "items_in_this_process": self.items_here,
            "worker_cpu_seconds": round(self.worker_cpu_seconds, 2),
            "worker_peak_megabytes": round(sum(self.worker_peak_bytes.values()) / 1e6),
            "fallback": self.fallback,
        }


class ProcessPoolExecutor(futures.ProcessPoolExecutor):
    """Keep a shared pool busy until even an abandoned future has finished."""

    owner: WorkerPool | None = None

    def submit[**P, T](self, fn: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs) -> Future[T]:
        future = super().submit(fn, *args, **kwargs)
        # The submitting caller still holds its own use here. A timeout or early stop can
        # return that use before the last running or queued chunk completes.
        owner = self.owner
        if owner is not None:
            owner.track(self, future)
        return future


class WorkerPool:
    """One pool of spawned worker processes, started on demand and retired when idle."""

    def __init__(self, *, below_normal_priority: bool = True) -> None:
        self._lock = threading.Lock()
        self._executor: ProcessPoolExecutor | None = None
        self._private: set[ProcessPoolExecutor] = set()
        self._size = 0
        self._users = 0
        self._idle_timer: threading.Timer | None = None
        self._deadline = 0.0
        self._below_normal = below_normal_priority
        self._registered = False
        # ``close``: no executor starts again until ``reopen`` (the window that used it closed).
        self._closed = False
        self.started = 0

    @property
    def size(self) -> int:
        return self._size

    @property
    def closed(self) -> bool:
        return self._closed

    def _new_executor(self, processes: int) -> ProcessPoolExecutor | None:
        try:
            return ProcessPoolExecutor(
                max_workers=processes,
                mp_context=multiprocessing.get_context("spawn"),
                initializer=initialize_package_worker,
                initargs=(worker_installation(), self._below_normal),
            )
        except (OSError, ValueError, RuntimeError, NotImplementedError) as error:
            _LOGGER.warning("Worker processes are not available: %s", error)
            return None

    @contextlib.contextmanager
    def isolated(self) -> Iterator[ProcessPoolExecutor]:
        """One private worker for a suspect window. Closing the pool ends it too."""
        with self._lock:
            executor = None if self._closed else self._new_executor(1)
            if executor is None:
                raise RuntimeError(_RESTART_FAILED)
            self._private.add(executor)
        try:
            yield executor
        finally:
            with self._lock:
                owned = executor in self._private
                self._private.discard(executor)
            if owned:
                self._close(executor, wait_seconds=0.5)

    def acquire(self, processes: int) -> ProcessPoolExecutor | None:
        """The pool, with at least ``processes`` workers when no other computation uses it (a
        smaller pool in use is shared); None when worker processes cannot start here."""

        with self._lock:
            if self._closed:
                return None
            if self._executor is not None and self._size < processes and self._users == 0:
                self._cancel_idle()
                self._close(self._executor, wait_seconds=2.0)
                self._executor = None
            if self._executor is None:
                self._executor = self._new_executor(processes)
                if self._executor is None:
                    return None
                self._executor.owner = self
                self._size = processes
                self.started += 1
                if not self._registered:
                    atexit.register(self.shutdown)
                    self._registered = True
            self._users += 1
            return self._executor

    def track(self, executor: ProcessPoolExecutor, future: Future[Any]) -> None:
        with self._lock:
            if executor is not self._executor:
                return
            self._users += 1
        # An already finished future calls this immediately, outside the lock.
        future.add_done_callback(lambda _: self.release(executor))

    def release(self, executor: ProcessPoolExecutor | None, *, broken: bool = False) -> None:
        with self._lock:
            if executor is None or executor is not self._executor:
                return
            self._users = max(0, self._users - 1)
            if not broken:
                if not self._users:
                    self._deadline = time.monotonic() + IDLE_SECONDS
                    if self._idle_timer is None:
                        self._arm_idle(IDLE_SECONDS)
                return
            self._cancel_idle()
            self._executor, self._size, self._users = None, 0, 0
        self._close(executor, wait_seconds=0.5)

    def _arm_idle(self, delay: float) -> None:
        # Reuse one wake-up across a burst of reads, instead of a thread per request.
        timer = threading.Timer(delay, self._expire)
        timer.name = "worker-pool-idle"
        timer.daemon = True
        self._idle_timer = timer
        timer.start()

    def _cancel_idle(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None

    def _expire(self) -> None:
        with self._lock:
            if self._idle_timer is not threading.current_thread():
                return  # close, shutdown or replacement won the race
            self._idle_timer = None
            executor = self._executor
            if self._users or executor is None:
                return
            remaining = self._deadline - time.monotonic()
            if remaining > 0:
                self._arm_idle(remaining)
                return
            self._executor, self._size = None, 0
        # Idle retirement never cancels work or joins a process on the caller's thread.
        executor.shutdown(wait=True)

    def shutdown(self, *, wait_seconds: float = 2.0) -> None:
        """End the workers: pending chunks are dropped, running ones get ``wait_seconds``."""

        with self._lock:
            workers = self._detach()
        for executor in workers:
            self._close(executor, wait_seconds=wait_seconds)

    def _detach(self) -> set[ProcessPoolExecutor]:
        self._cancel_idle()
        self._users = 0
        workers, self._private = self._private, set()
        if self._executor is not None:
            workers.add(self._executor)
            self._executor, self._size = None, 0
        return workers

    def close(self, *, wait_seconds: float = 2.0) -> None:
        """End the workers for good: no shared or private process starts until reopen."""
        with self._lock:
            self._closed = True
            workers = self._detach()
        for executor in workers:
            self._close(executor, wait_seconds=wait_seconds)

    def reopen(self) -> None:
        with self._lock:
            self._closed = False

    @staticmethod
    def _close(executor: ProcessPoolExecutor, *, wait_seconds: float) -> None:
        # 0.8.35 release: the executor's own shutdown (in a helper thread, bounded by
        # ``wait_seconds``) joins every worker it started, including one spawned on demand after
        # the snapshot below; a list taken before a shutdown(wait=False) missed such a worker on
        # Linux, which then outlived the pool. What is still alive afterwards is ended.
        processes = dict(getattr(executor, "_processes", None) or {})
        closer = threading.Thread(
            target=executor.shutdown,
            kwargs={"wait": True, "cancel_futures": True},
            name="worker-pool-close",
            daemon=True,
        )
        closer.start()
        closer.join(max(0.0, wait_seconds))
        processes.update(getattr(executor, "_processes", None) or {})
        for process in processes.values():
            with contextlib.suppress(OSError, ValueError, AttributeError):
                if process.is_alive():
                    process.terminate()
                    process.join(1.0)
                if process.is_alive():
                    process.kill()
                    process.join(1.0)


SHARED_POOL: Final = WorkerPool()
# 0.8.37 (part SC, U-01): a pool of its own for whole reads (``worker_reads.read_in_worker``: the
# Albums index and facts, Home's long-paths check, the Library spelling caches), of at most
# :data:`WHOLE_READ_PROCESSES` workers, so such a read never waits behind the slices of a
# whole-library computation in the shared pool (a first approval's spelling read waited behind
# the Review queue's read and the write took 21 s instead of 12 s at 300,000 tracks).
READ_POOL: Final = WorkerPool()
WHOLE_READ_PROCESSES: Final = 4


def shutdown_worker_pool(*, wait_seconds: float = 2.0) -> None:
    """End the shared pool's workers and the whole reads' (the window closing, a server
    stopping, the tests)."""

    SHARED_POOL.shutdown(wait_seconds=wait_seconds)
    READ_POOL.shutdown(wait_seconds=wait_seconds)


def chunk_size_for(count: int, processes: int) -> int:
    """About four chunks per worker, at most :data:`MAX_CHUNK` items each."""

    if count <= 0 or processes <= 0:
        return 1
    return max(1, min(MAX_CHUNK, math.ceil(count / (processes * 4))))


def _lost_item_name(item: object, number: int) -> str:
    # Never print an arbitrary task document or its repr. Display paths only for file inputs.
    path = getattr(item, "path", item)
    if isinstance(path, tuple) and path:
        path = path[1] if len(path) > 1 and isinstance(path[0], int) else path[0]
    if isinstance(path, PurePath) or (isinstance(path, str) and PurePath(path).is_absolute()):
        return str(path)
    return f"item {number}"


class _PrivateWorker:
    """Keep one worker for the unresolved window, replacing it only after a crash."""

    def __init__(self, pool: WorkerPool) -> None:
        self.pool = pool
        self._resources = contextlib.ExitStack()
        self._executor: ProcessPoolExecutor | None = None

    def close(self) -> None:
        self._executor = None
        self._resources.close()

    def read[T, R](
        self,
        function: Callable[[T], R],
        items: Sequence[T],
        start: int,
        end: int,
        stats: ParallelStats,
        should_stop: Callable[[], bool] | None,
        on_close: Callable[[list[Future[Any]]], None] | None,
        on_worker_loss: Callable[[T, str], R] | None,
        shared_reads: bool,
    ) -> Generator[R, None, bool]:
        """Bisect only a lost chunk, left half first. False means the caller stopped."""
        ranges = [(start, end)]
        while ranges:
            left, right = ranges.pop()
            if should_stop is not None and should_stop():
                return False
            try:
                if self._executor is None:
                    self._executor = self._resources.enter_context(self.pool.isolated())
                    ready = _result_unless_stopped(self._executor.submit(os.getpid), should_stop)
                    if ready is None or (should_stop is not None and should_stop()):
                        return False
                future = _submit_chunk(
                    self._executor, function, items[left:right], shared_reads, should_stop
                )
                if future is None:
                    return False
            except (OSError, RuntimeError) as error:
                raise RuntimeError(_RESTART_FAILED) from error
            try:
                done = _result_unless_stopped(future, should_stop)
            except BrokenProcessPool as error:
                self.close()
                if should_stop is not None and should_stop():
                    return False
                if self.pool.closed:
                    raise RuntimeError(_RESTART_FAILED) from error
                if right - left > 1:
                    middle = (left + right) // 2
                    ranges.extend(((middle, right), (left, middle)))
                    continue
                if on_worker_loss is None:
                    name = _lost_item_name(items[left], left + 1)
                    raise RuntimeError(
                        f"BeatNeat's helper process stopped while reading {name}."
                    ) from error
                yield on_worker_loss(items[left], WORKER_LOST)
                continue
            if done is None:
                if not future.cancel() and not future.done() and on_close is not None:
                    on_close([future])
                return False
            outcomes, cpu, peak, pid = done
            stats.note_chunk(cpu, peak, pid, len(outcomes))
            for ok, value in outcomes:
                if not ok:
                    raise value
                yield value
        return True


def ordered_map[T, R](
    function: Callable[[T], R],
    items: Sequence[T],
    *,
    processes: int,
    chunk_size: int | None = None,
    window: int | None = None,
    pool: WorkerPool | None = None,
    stats: ParallelStats | None = None,
    minimum_items: int = MINIMUM_ITEMS,
    pause: Callable[[], None] | None = None,
    on_close: Callable[[list[Future[Any]]], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    on_worker_loss: Callable[[T, str], R] | None = None,
    shared_reads: bool = False,
) -> Generator[R]:
    """Yield ``function(item)`` for each item, in order, worked in up to ``processes`` worker
    processes (see the module).

    At most ``window`` chunks are in flight (two per process by default, so a worker finds its
    next chunk waiting while this process takes the results in order; work that must not run
    more than ``processes`` at once, such as reads of the network share, passes
    ``window=processes``). A consumer that stops early leaves the rest unworked (chunks already
    handed out finish in their workers). An item's exception is raised when its turn comes.
    ``pause`` (for example ``gui_yield.pause_for_gui``) is called before each item worked in
    this process. ``on_close`` (0.8.64) is handed the chunks still being worked in workers when
    the consumer stops early, before the workers are let go (to tell them to stop and wait for
    them). ``should_stop`` (0.8.64 review): asked before each chunk is handed out or worked
    here, and every :data:`STOP_POLL_SECONDS` while a chunk is awaited; once it answers True no
    further chunk goes out and the results end at once (the chunks still out go to
    ``on_close``). If a worker dies again, a private worker bisects lost chunks.
    ``on_worker_loss(item, reason)`` supplies a per-file failure result when a single item
    stops that worker. Without it, the error is raised in order."""

    chosen = pool if pool is not None else SHARED_POOL
    counted = stats if stats is not None else ParallelStats()
    # 0.8.36 (part RC): a worker process never starts workers of its own (a read that runs in a
    # worker and itself reads in parallel works its items there).
    if in_worker_process():
        processes = 1
    if processes <= 1 or len(items) < max(2, minimum_items):
        counted.processes = 1
        yield from _here(function, items, 0, counted, pause, should_stop, shared_reads)
        return
    executor = chosen.acquire(processes)
    if executor is None:
        counted.processes = 1
        counted.fallback = "unavailable"
        yield from _here(function, items, 0, counted, pause, should_stop, shared_reads)
        return
    counted.processes = processes
    size = chunk_size or chunk_size_for(len(items), processes)
    in_flight = max(1, window if window is not None else 2 * processes)
    starts = range(0, len(items), size)
    pending: deque[tuple[int, Future[Any] | None]] = deque()
    retried = False
    broken_on_submit = False
    shut_down = False
    next_chunk = 0
    private = _PrivateWorker(chosen)

    def submit(start: int) -> Future[Any] | None:
        """The chunk's future; None when the pool was shut down meanwhile (0.8.36: the window
        closed while a read ran), and every later chunk is worked here."""

        nonlocal shut_down, broken_on_submit
        if shut_down or broken_on_submit or executor is None:
            return None
        try:
            return _submit_chunk(
                executor, function, items[start : start + size], shared_reads, should_stop
            )
        except BrokenProcessPool as error:
            # A worker can die between two submissions. Handle the break in chunk order,
            # just like one reported by result(), after delivering any earlier results.
            broken_on_submit = True
            failed: Future[Any] = Future()
            failed.set_exception(error)
            return failed
        except RuntimeError as error:
            if retried:
                raise RuntimeError(_RESTART_FAILED) from error
            shut_down = True
            counted.fallback = f"shut down: {error}"[:200]
            return None

    def stopping() -> bool:
        return should_stop is not None and should_stop()

    try:
        while pending or next_chunk < len(starts):
            if not pending and executor is None:
                private.close()
                # The suspect window has been drained. Only new work goes back to the pool.
                if stopping():
                    return
                executor = chosen.acquire(processes)
                if executor is None:
                    raise RuntimeError(_RESTART_FAILED)
            while executor is not None and next_chunk < len(starts) and len(pending) < in_flight:
                if stopping():
                    return
                start = starts[next_chunk]
                pending.append((start, submit(start)))
                next_chunk += 1
            start, future = pending.popleft()
            outcomes: list[tuple[bool, Any]] | None = None
            try:
                if future is not None:
                    done = _result_unless_stopped(future, should_stop)
                    if done is None:
                        # Asked to stop while the chunk is worked: it goes to ``on_close`` with
                        # the others still out.
                        pending.appendleft((start, future))
                        return
                    outcomes, cpu, peak, pid = done
            except BrokenProcessPool as error:
                chosen.release(executor, broken=True)
                executor = None
                if stopping():
                    return
                if retried:
                    counted.fallback = "broken: isolating unfinished items"
                    _LOGGER.warning("Worker pool stopped again, isolating unfinished items")
                else:
                    executor = chosen.acquire(processes)
                    if executor is None:
                        counted.fallback = "broken: could not restart"
                        raise RuntimeError(_RESTART_FAILED) from error
                    _LOGGER.info("Worker pool stopped, retrying unfinished chunks once")
                retried = True
                broken_on_submit = False
                # Only the bounded window is outstanding. Its later results can already be
                # complete. Keep them in place, including any item errors due in their turn.
                pending.appendleft((start, future))
                for _ in range(len(pending)):
                    if stopping():
                        return
                    index, later = pending.popleft()
                    if (
                        later is None
                        or not later.done()
                        or later.cancelled()
                        or isinstance(later.exception(), BrokenProcessPool)
                    ):
                        later = submit(index)
                    pending.append((index, later))
                continue
            except Exception as error:  # a chunk that could not cross the boundary (or cancelled)
                if retried:
                    raise
                counted.fallback = f"{type(error).__name__}: {error}"[:200]
                outcomes = None
            if executor is not None and next_chunk < len(starts) and not stopping():
                following = starts[next_chunk]
                pending.append((following, submit(following)))
                next_chunk += 1
            if outcomes is None and retried:
                finished = yield from private.read(
                    function,
                    items,
                    start,
                    min(start + size, len(items)),
                    counted,
                    should_stop,
                    on_close,
                    on_worker_loss,
                    shared_reads,
                )
                if not finished:
                    return
                continue
            if outcomes is None:
                yield from _here(
                    function,
                    items[start : start + size],
                    0,
                    counted,
                    pause,
                    should_stop,
                    shared_reads,
                )
                continue
            counted.note_chunk(cpu, peak, pid, len(outcomes))
            for ok, value in outcomes:
                if not ok:
                    raise value
                yield value
    finally:
        private.close()
        running: list[Future[Any]] = []
        for _start, future in pending:
            if future is not None and not future.cancel() and not future.done():
                running.append(future)
        try:
            if running and on_close is not None:
                on_close(running)
        finally:
            if executor is not None:
                chosen.release(executor, broken=broken_on_submit)


def _result_unless_stopped(
    future: Future[Any], should_stop: Callable[[], bool] | None
) -> Any | None:
    """The chunk's result (or its error, raised); None once ``should_stop`` answered True while
    it was awaited (looked at every :data:`STOP_POLL_SECONDS`)."""

    if should_stop is None:
        return future.result()
    while True:
        try:
            return future.result(timeout=STOP_POLL_SECONDS)
        except TimeoutError:
            if future.done():
                # Finished as the wait ended, or the worker's own TimeoutError: its outcome.
                return future.result()
            if should_stop():
                return None


def _here[T, R](
    function: Callable[[T], R],
    items: Sequence[T],
    start: int,
    stats: ParallelStats,
    pause: Callable[[], None] | None,
    should_stop: Callable[[], bool] | None = None,
    shared_reads: bool = False,
) -> Generator[R]:
    for index in range(start, len(items)):
        if should_stop is not None and should_stop():
            return
        if pause is not None:
            pause()
        stats.items_here += 1
        if shared_reads:
            with read_slot(should_stop) as acquired:
                if not acquired:
                    return
                value = function(items[index])
            yield value
        else:
            yield function(items[index])


__all__ = [
    "AUTOMATIC",
    "DEFAULT_READ_LANES",
    "MAX_READ_LANES",
    "MAX_WORKER_PROCESSES",
    "READ_POOL",
    "SHARED_POOL",
    "STOP_POLL_SECONDS",
    "WHOLE_READ_PROCESSES",
    "WORKER_LOST",
    "ParallelStats",
    "WorkerPool",
    "automatic_worker_processes",
    "available_memory",
    "chunk_size_for",
    "configure_worker_processes",
    "configured_worker_processes",
    "file_read_processes",
    "in_multiprocessing_child",
    "in_worker_process",
    "ordered_map",
    "ordered_reads",
    "physical_cores",
    "read_lanes",
    "read_slot",
    "shutdown_worker_pool",
    "submit_read",
    "worker_processes",
]
