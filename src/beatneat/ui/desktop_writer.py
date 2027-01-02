"""The desktop app's database writer lease (0.7.80).

The automation API and MCP servers take the database writer lease (``db/writer_lease.py``) and run
startup recovery only while they hold it (``automation/writer_readiness.py``). Until 0.7.80 the
desktop app took no lease: ``ui/app.py`` ran ``recover_interrupted_jobs`` (every running scan job
and every queued or running research run marked interrupted, ``stale_before`` = now) and the cover,
file, bulk and lossless recovery passes (``RECOVERY_INTENT`` and a classification appended to every
transaction without a terminal event, its staged copy set aside) before its window, even while a
server held the lease with that work in flight, as when the desktop was started beside a running API
server. A server started beside an open desktop did the same to the desktop's work, and both wrote
at once.

The desktop is now a lease holder like the servers (kind ``desktop app``):

* **Free at start** (no holder, a stale one, or a holder whose process on this computer is gone):
  the desktop takes the lease, holds writes and starts recovery once the window is shown.
  It keeps the lease fresh through the last running recovery step, even on close. A
  server started meanwhile is read-only (HTTP 503 ``writer_lease_unavailable`` naming the desktop)
  and takes the lease, with its own recovery, within about 20 s of the desktop closing.
* **Held by another live process**: the desktop skips startup recovery (it belongs to the holder,
  which recovers whenever it takes the lease) and runs read-only: the lease's write guard refuses
  every database write before it runs (``WriterLeaseUnavailableError``), and the window says so.
  Journaled media, recovery-folder and Plex writes record their intent first, so the refusal comes
  before any file or Plex change; the three that change files first (truncated-frame repair,
  backup pruning, Clear All) ask ``check_change`` before they start. A scheduled database restore
  is postponed (``ui/app.py``, ``db/writer_lease.live_holder``).
* **Taken later, on demand**: a read-only desktop never takes the lease in the background (an idle
  window would otherwise take it in the seconds a server restarts for a deploy); a write it
  attempts retries the lease (at most every 10 s). When that takes it, startup recovery runs in
  its own thread first and every write is refused meanwhile (``WriterRecoveringError``, the
  attempt that took the lease included); a recovery that raises keeps the desktop read-only
  (``DesktopRecoveryFailedError``) until it is restarted, just as at startup.
* **Taken over from the automation API server** (``ui/writer_takeover.py``): the read-only
  window's "Take over writing…" asks that server to drain and exit, after a confirmation naming
  it, and then takes the lease through ``check_change`` (recovery first, as above). A holder that
  is another desktop or the MCP server has no drain route: the window explains and asks nothing.
* **Handed to a running automation API server** (0.8.59, ``ui/writer_handover.py``): a window
  that writes, beside a read-only server, offers "Hand writing to the server…". Once nothing
  runs here, ``begin_handover`` refuses every new change (``DesktopHandingOverError``) and keeps
  the lease from being taken again here, ``release_for_handover`` lets go of it, the server takes
  it, and ``end_handover`` leaves this window read-only beside the server that writes now
  (``observe_holder`` names it). When the server does not take it in time, ``take_back`` takes it
  again (recovery first, as above).

``DesktopWriter`` is Qt-free: the window listens (``add_listener``, called from any thread) and
redraws on its own thread.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePath
from typing import Any, Final, Literal, Protocol

from beatneat.application.upgrade_reservation import (
    UPDATE_PENDING_MESSAGE,
    UpgradeReservation,
    UpgradeReservationStore,
)
from beatneat.db.writer_lease import (
    LeaseHolder,
    WriterLease,
    WriterLeaseUnavailableError,
    WriterRecoveringError,
)
from beatneat.installation_guard import (
    INSTALLATION_CHANGED_MESSAGE,
    InstallationChangedError,
    check_installation_admission,
    installation_changed,
)
from beatneat.logging import diagnostic_event
from beatneat.ui import messages_pages as words
from beatneat.ui import review_messages as short
from beatneat.writing_authority import this_job_changes_files

DESKTOP_WRITER_KIND: Final = "desktop app"

DesktopWriterState = Literal["read_only", "recovering", "ready", "recovery_failed"]


class DesktopRecoveryFailedError(WriterLeaseUnavailableError):
    """The desktop took the lease later but its startup recovery raised (0.7.80)."""

    code = "desktop_recovery_failed"


class DesktopHandingOverError(WriterLeaseUnavailableError):
    """This desktop is handing writing to the automation server (0.8.59): no new change."""

    code = "desktop_handing_over"
    retry_after_seconds = 30


# 0.8.59: why a change is refused while the window hands writing to the automation server.
HANDING_OVER_MESSAGE: Final = (
    "Handing writing to the background server: this window starts no new change meanwhile. "
    "When it has finished, changes run on the server (or here again, if the server did not take "
    "writing)."
)


class LeaseHandle(Protocol):
    """What ``DesktopWriter`` uses of ``WriterLease`` (fakes in tests)."""

    held: bool
    other_holder: str | None
    on_acquired: Callable[[bool], None] | None
    admit: Callable[[], None] | None

    def start(self) -> bool: ...

    def acquire(self) -> bool: ...

    def stop(self) -> bool | None: ...

    def exempt(self) -> AbstractContextManager[None]: ...


class DesktopWriter:
    """Take the writer lease for the desktop; recover only while holding it (see the module).

    ``recover`` is the desktop's startup recovery; it returns how many interrupted scan jobs and
    research runs it released (``MainWindow.resume_recovered_jobs``).
    """

    def __init__(
        self,
        lease: LeaseHandle,
        *,
        recover: Callable[[], int],
        start_thread: Callable[[Callable[[], None]], None] | None = None,
        defer_start: bool = False,
    ) -> None:
        self._lease = lease
        self._recover = recover
        self._start_thread = start_thread or _start_recovery_thread
        self._defer_start = defer_start
        self._pending = False
        self._running = False
        self._stopping = False
        self._after_release: Callable[[], None] | None = None
        # 0.9.11: whether ``stop`` has given writing back, and whether it has ended.
        self._given_back = False
        self._stopped = threading.Event()
        self._progress = ""
        self._unclosed: tuple[str, ...] = ()
        # 0.9.2: files this recovery couldn't move after their album.
        self.album_files_left: tuple[str, ...] = ()
        self.hidden_folders_left: tuple[str, ...] = ()
        self.failed_checks: tuple[str, ...] = ()
        self.recovery_started_at: datetime | None = None
        self._lock = threading.Lock()
        self._state: DesktopWriterState = "read_only"
        self._recovery_runs = 0
        self._recovered_jobs = 0
        self._recovery_error: str | None = None
        self._listeners: list[Callable[[], None]] = []
        self._takeover = threading.local()
        # 0.8.59: handing writing to the automation server (ui/writer_handover.py).
        self._handing_over = False
        database = lease.database_path if isinstance(lease, WriterLease) else None
        self._upgrade = UpgradeReservationStore(database.parent) if database is not None else None
        lease.on_acquired = self._lease_acquired
        lease.admit = self.admit
        if isinstance(lease, WriterLease) and self._upgrade is not None:
            lease.before_acquire = self._before_acquire

    @property
    def automation_lease(self) -> WriterLease | None:
        """Share the window's concrete lease with its automation service."""
        return self._lease if isinstance(self._lease, WriterLease) else None

    def _before_acquire(self) -> str | None:
        if self._stopping or self._state == "recovering":
            # A worker that lost its lease must not take a new lease via an exempt write.
            return "This window is closing or still checking interrupted work."
        if self._handing_over:
            # 0.8.59: the hand-over released the lease for the server; nothing here retakes it.
            return HANDING_OVER_MESSAGE
        try:
            check_installation_admission()
        except InstallationChangedError:
            return INSTALLATION_CHANGED_MESSAGE
        store = self._upgrade
        if store is None or not store.pending():
            return None
        expected = getattr(self._takeover, "reservation", None)
        return (
            None if expected is not None and store.current() == expected else UPDATE_PENDING_MESSAGE
        )

    # ---- lifecycle ----------------------------------------------------------------------------
    def start(self) -> bool:
        """Take the lease and block writes until recovery, optionally deferred until show.

        ``False``: another live process holds the lease; nothing was recovered and every write
        is refused until a later write takes it. Synchronous callers still see exceptions.
        """

        try:
            held = self._lease.start()
            if held and self._defer_start:
                with self._lock:
                    self._pending = True
            elif held:
                self._run_recovery(propagate=True)
        except BaseException:
            self._lease.stop()
            raise
        return held

    def start_pending_recovery(self) -> None:
        """After first paint, dispatch exactly once. The lease already refuses changes."""
        with self._lock:
            if not self._pending or self._stopping:
                return
            self._pending = False
        self._dispatch()

    def stop(
        self, *, after_release: Callable[[], None] | None = None, release: bool = True
    ) -> bool:
        """Never tear down a lease or its engine beneath a worker handling a receipt.

        0.9.11: whether writing was given back. False: the check for interrupted work still runs
        and gives it back at its end (``wait_until_stopped``), or a change still runs (``release``
        False, or a file step that did not end), so this process must end with the role."""
        with self._lock:
            if self._stopping:
                return self._given_back
            self._stopping = True
            self._pending = False
            self._listeners.clear()
            if self._running:
                self._after_release = after_release
                return False
        if not release:
            self.keep_the_role()
            return False
        return self._release(after_release)

    def _release(self, after_release: Callable[[], None] | None) -> bool:
        self._given_back = self._lease.stop() is not False
        if self._given_back and after_release is not None:
            after_release()
        self._stopped.set()
        return self._given_back

    def wait_until_stopped(self, wait_seconds: float) -> bool:
        """After ``stop``: wait for the check for interrupted work. Whether writing was given
        back."""

        self._stopped.wait(max(0.0, wait_seconds))
        return self._given_back

    def keep_the_role(self) -> None:
        """A change of this process still runs: refuse every later one, and leave the role in its
        name for the end of the process (0.9.11)."""

        if isinstance(self._lease, WriterLease):
            self._lease.stop(release=False)

    def changes_running(self) -> tuple[str, ...]:
        """This window's jobs that change files now (``writing_authority``)."""

        lease = self._lease
        return lease.changes_running() if isinstance(lease, WriterLease) else ()

    @property
    def recovery_progress(self) -> str:
        return self._progress

    def report_recovery(self, message: str) -> None:
        """A safe boundary between complete families. Closing leaves the rest for next time."""
        if self._stopping or not self._lease.held:
            raise WriterLeaseUnavailableError("Recovery stopped before the next check.")
        self._progress = message
        self._notify()

    @property
    def unclosed_changes(self) -> tuple[str, ...]:
        return self._unclosed

    def warn_unclosed(self, names: tuple[str, ...]) -> None:
        self._unclosed = names

    def warn_left(self, names: tuple[str, ...]) -> None:
        self.album_files_left = names

    def warn_folders(self, places: tuple[str, ...]) -> None:
        self.hidden_folders_left = places

    def warn_checks(self, checks: tuple[str, ...]) -> None:
        """Plain names only, including checks which do not block writes."""
        self.failed_checks = checks

    # ---- recovery -----------------------------------------------------------------------------
    def _lease_acquired(self, at_start: bool) -> None:
        try:
            check_installation_admission()
        except InstallationChangedError:
            if isinstance(self._lease, WriterLease):
                self._lease.release()
            return
        expected = getattr(self._takeover, "reservation", None)
        if expected is not None and self._upgrade is not None and not self._upgrade.clear(expected):
            # The marker was replaced after the lease check. Leave it intact
            # and release our row before any recovery can start.
            if isinstance(self._lease, WriterLease):
                self._lease.release()
            return
        with self._lock:
            if self._stopping or self._state in {"recovering", "recovery_failed"}:
                return
            # Marked before the thread starts, so the write that took the lease is refused too.
            self._state = "recovering"
            self._unclosed = ()
            self.album_files_left = ()
            self.hidden_folders_left = ()
            self.failed_checks = ()
            self.recovery_started_at = datetime.now(UTC)
        if at_start:
            return  # start() either runs recovery or waits for the window to show
        self._notify()
        self._dispatch()

    def _dispatch(self) -> None:
        try:
            self._start_thread(self._recover_later)
        except Exception as exc:
            with self._lock:
                self._state = "recovery_failed"
                self._recovery_error = self._failed(exc)
                self._recovery_runs += 1
            self._notify()

    def _failed(self, error: Exception) -> str:
        """What the window says: the kind of error and the step. The log also has the reason."""

        steps = getattr(error, "recovery_steps", ()) or self.failed_checks
        step = steps[0] if steps else self._progress.removesuffix(".").removeprefix("Checking ")
        if not self.failed_checks and step:
            self.failed_checks = tuple(steps) or (step,)
        diagnostic_event(
            "startup_recovery_failed",
            step=step or "before the first step",
            error=type(error).__name__,
            reason=str(error)[:1000],
        )
        return f"{type(error).__name__} while checking {step}" if step else type(error).__name__

    def _run_recovery(self, *, propagate: bool) -> None:
        """Recover in this thread (its writes skip ``admit``); a failure keeps writes refused."""

        with self._lock:
            self._state = "recovering"
            self._recovery_runs += 1
        try:
            check_installation_admission()
            if not self._lease.held:
                raise WriterLeaseUnavailableError("Writing was handed to another process.")
            with self._lease.exempt():
                released = self._recover()
            if not self._lease.held:
                raise WriterLeaseUnavailableError("Writing was handed to another process.")
        except Exception as exc:
            with self._lock:
                self._state = "recovery_failed"
                self._recovery_error = self._failed(exc)
            if propagate:
                raise
            return
        with self._lock:
            self._state = "ready"
            self._recovered_jobs = int(released or 0)
            self._recovery_error = None

    def _recover_later(self) -> None:
        with self._lock:
            self._running = not self._stopping
            if not self._running:
                return
        try:
            self._run_recovery(propagate=False)
        finally:
            with self._lock:
                self._running = False
                self._progress = ""
                closing = self._stopping
            if closing:
                self._release(self._after_release)
            else:
                self._notify()

    # ---- admission ----------------------------------------------------------------------------
    def admit(self) -> None:
        """The write guard's check while the lease is held (raises to refuse)."""

        if self._stopping:
            raise WriterLeaseUnavailableError("This window is closing.")
        if self._handing_over and not this_job_changes_files():
            raise DesktopHandingOverError(HANDING_OVER_MESSAGE)
        state = self._state
        if state == "recovering":
            raise WriterRecoveringError(
                "writer_recovering: this desktop app took the database writer lease and is "
                "running startup recovery first; changes are refused until it has finished. "
                "Try again in a moment."
            )
        if state == "recovery_failed":
            raise DesktopRecoveryFailedError(
                "desktop_recovery_failed: startup recovery failed after this desktop app took "
                f"the database writer lease ({self._recovery_error or 'error'}); the window stays "
                "read-only. Close BeatNeat and start it again."
            )

    def check_change(self) -> str | None:
        """Before a change whose first step is not a database write: why it is refused, or ``None``.

        Truncated-frame repair, backup pruning and Clear All change files before (or without)
        any database write, so the guard alone would refuse them only afterwards. A read-only
        desktop first tries to take the lease, as a write does; when that takes it, startup
        recovery starts and the change is refused until it has finished.
        """

        try:
            check_installation_admission()
        except InstallationChangedError:
            return INSTALLATION_CHANGED_MESSAGE
        if self.state == "read_only":
            self._lease.acquire()
        return self.refusal()

    def check_takeover(self, holder: str, identifier: str) -> str | None:
        """Try an exact reservation issued to this window by its authenticated drain."""
        self._takeover.reservation = UpgradeReservation(identifier, holder, _API_SERVER_KIND)
        try:
            return self.check_change()
        finally:
            self._takeover.reservation = None

    def refusal(self) -> str | None:
        """Why a write would be refused now, or ``None`` when writes are accepted."""

        if installation_changed():
            return INSTALLATION_CHANGED_MESSAGE
        state = self.state
        if state == "ready":
            return None
        if state == "read_only":
            if (record := self.holder_record) is not None and record.quiet_since:
                return record.describe()
            return self._before_acquire() or read_only_reason(self._lease.other_holder)
        try:
            self.admit()
        except WriterLeaseUnavailableError as exc:
            return str(exc)
        return None

    # ---- state --------------------------------------------------------------------------------
    @property
    def state(self) -> DesktopWriterState:
        if installation_changed():
            return "read_only"
        with self._lock:
            state = self._state
            handing_over = self._handing_over
        if state in {"recovering", "recovery_failed"}:
            return state
        if handing_over:
            return "read_only"  # 0.8.59: no change starts here while writing is handed over
        return "ready" if self._lease.held else "read_only"

    # ---- 0.8.59: hand writing to the automation server (ui/writer_handover.py) ----------------
    @property
    def handing_over(self) -> bool:
        return self._handing_over

    @property
    def lease_holder_id(self) -> str | None:
        """This window's own holder id (``host:pid:token``), for the hand-over's checks."""

        holder = getattr(self._lease, "holder", None)
        return holder if isinstance(holder, str) else None

    def begin_handover(self) -> str | None:
        """Stop starting changes here before writing is handed to the server.

        From now on every database write here is refused (``DesktopHandingOverError``), except
        those of a change that runs already (0.9.11: ``release_for_handover`` waits for it), and
        the lease is not taken again by a write or ``check_change``. Returns why the hand-over
        cannot start (this window does not write now), else ``None``.
        """

        with self._lock:
            if self._handing_over:
                return HANDING_OVER_MESSAGE
            if self._state in {"recovering", "recovery_failed"} or not self._lease.held:
                return "This window is not writing now, so it has nothing to hand over."
            if installation_changed():
                return INSTALLATION_CHANGED_MESSAGE
            self._handing_over = True
        self._notify()
        return None

    def release_for_handover(self) -> bool:
        """Let go of the lease for the server (``begin_handover`` first; a worker thread).
        0.9.11: False when a change here did not end in time: this window writes still."""

        if not self._handing_over:
            raise RuntimeError("release_for_handover needs begin_handover first")
        release = getattr(self._lease, "release", None)
        return not callable(release) or release() is not False

    def observe_holder(self) -> LeaseHolder | None:
        """Who holds the lease now, read without writing (a worker thread)."""

        observe = getattr(self._lease, "observe", None)
        record = observe() if callable(observe) else None
        return record if isinstance(record, LeaseHolder) else None

    def end_handover(self) -> None:
        """The hand-over has ended (handed over or taken back): writes follow the lease again."""

        with self._lock:
            if not self._handing_over:
                return
            self._handing_over = False
        self._notify()

    def take_back(self) -> bool:
        """End the hand-over and take the lease again (the server did not take it).

        Taking it runs startup recovery first, as any later acquisition does (``check_change``),
        so work the server may have started is recovered before this window writes again.
        """

        self.end_handover()
        acquired = bool(self._lease.acquire())
        self._notify()
        return acquired

    @property
    def holder(self) -> str | None:
        """The other process holding the lease when this desktop could not take it."""

        return self._lease.other_holder

    def role_seems_free(self) -> bool:
        """Whether no living program is known to write (0.9.9), read without the database."""

        seems_free = getattr(self._lease, "seems_free", None)  # a lease fake may lack it
        return bool(seems_free()) if callable(seems_free) else self.holder is None

    @property
    def holder_record(self) -> LeaseHolder | None:
        """The other holder's kind, process and holder id (``None`` when unknown)."""

        record = getattr(self._lease, "other_holder_record", None)  # a lease fake may lack it
        return record if isinstance(record, LeaseHolder) else None

    @property
    def recovery_runs(self) -> int:
        return self._recovery_runs

    @property
    def recovered_jobs(self) -> int:
        """Interrupted scan jobs and research runs the latest recovery released."""

        return self._recovered_jobs

    @property
    def recovery_error(self) -> str | None:
        return self._recovery_error

    # ---- listeners ----------------------------------------------------------------------------
    def add_listener(self, listener: Callable[[], None]) -> None:
        """Call ``listener`` (from any thread) whenever the state may have changed."""

        self._listeners.append(listener)

    def _notify(self) -> None:
        for listener in tuple(self._listeners):
            listener()


@dataclass(frozen=True, slots=True)
class WriteRefused:
    """A change the writer lease refused on a job's worker (0.8.x, unreleased, part X5).

    A worker reports failures as words, and a refusal then read like any error (Review's
    approval said "Review changed · refreshed current state"); the job returns this instead, so
    the window says why nothing (or only part) happened. ``done`` of ``total`` were recorded
    before the refusal.
    """

    message: str
    done: int = 0
    total: int = 0


def lease_refusal(exc: BaseException) -> WriterLeaseUnavailableError | None:
    """The writer lease's refusal behind ``exc`` (itself, its cause or its context), if any."""

    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        if isinstance(current, WriterLeaseUnavailableError):
            return current
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return None


def refusing_lease[T](action: Callable[..., T]) -> Callable[..., T | WriteRefused]:
    """``action``, returning a ``WriteRefused`` where the writer lease refused it."""

    def run(*args: Any, **kwargs: Any) -> T | WriteRefused:
        try:
            return action(*args, **kwargs)
        except Exception as exc:
            refusal = lease_refusal(exc)
            if refusal is None:
                raise
            return WriteRefused(str(refusal))

    return run


def review_status_words(text: str) -> str:
    """A Review refusal's first sentence, for Review's own status line, where space is short
    (0.8.x, unreleased, part X5): "Not approved · read-only: the automation server is writing."
    The whole sentence goes to its tooltip, the window's status line and the banner."""

    head, separator, _rest = text.partition(". ")
    return head + "." if separator else text


def unclosed_changes_message(names: tuple[str, ...]) -> str:
    """The start-up notice of the changes recovery could not close (0.8.65, ASF3 H1).

    Example: "BeatNeat could not close the interrupted change of A Song.mp3. It stays in
    Activity, and the next start tries again; every other interrupted change was recovered."
    """

    shown = ", ".join(names[:3]) + (f" and {len(names) - 3:,} more" if len(names) > 3 else "")
    change = "change" if len(names) == 1 else "changes"
    it = "It stays" if len(names) == 1 else "They stay"
    return (
        f"BeatNeat could not close the interrupted {change} of {shown}. {it} in Activity, "
        "and the next start tries again; every other interrupted change was recovered."
    )


def album_files_left_message(names: tuple[str, ...]) -> str:
    """The start-up notice of files that didn't follow their album after a crash (0.9.2)."""

    shown = ", ".join(PurePath(name).name for name in names[:3])
    more = f" and {len(names) - 3:,} more" if len(names) > 3 else ""
    stays = "stays in its" if len(names) == 1 else "stay in the"
    return (
        f"BeatNeat finished moving an album. {shown}{more} {stays} old folder. "
        "Activity says why, at the change that moved the album."
    )


def hidden_folders_message(places: tuple[str, ...]) -> str:
    """The start-up notice of folders whose files nobody can place (0.9.12)."""

    shown = ", ".join(places[:3])
    if len(places) > 3:
        shown += " · " + words.FOLDERS_MORE(n=len(places) - 3)
    return words.HIDDEN_FOLDERS_LEFT(n=len(places), places=shown)


def read_only_reason(holder: str | None) -> str:
    """The refusal of a read-only desktop's change, naming the holder."""

    return words.WINDOW_OTHER() + (f" ({holder})" if holder else "")


# The holder kinds ``ui/writer_takeover`` names (spelled here: that module imports this one).
_API_SERVER_KIND: Final = "automation API server"
_MCP_SERVER_KIND: Final = "automation MCP server"
READ_ONLY_SUMMARY: Final = (
    "Browsing works and keys can still be stored; every other change (settings, Review, Apply, "
    "scans, research, Plex) is refused until it stops."
)


def read_only_title(record: LeaseHolder | None) -> str:
    """The read-only banner's title, in plain words (0.8.x, unreleased; part Y): who is
    writing, never its process number or holder id ("Read-only: the automation server on this
    computer is writing")."""

    if record is None:
        return "Read-only: another BeatNeat process is writing"
    import socket

    here = record.host.casefold() == socket.gethostname().casefold()
    where = "on this computer" if here else "on another computer"
    if record.kind == _API_SERVER_KIND:
        return f"Read-only: the background server {where} is writing"
    if record.kind == _MCP_SERVER_KIND:
        return f"Read-only: the MCP server {where} is writing"
    if record.kind == DESKTOP_WRITER_KIND:
        return (
            "Read-only: another BeatNeat window is writing"
            if here
            else "Read-only: BeatNeat on another computer is writing"
        )
    return "Read-only: another BeatNeat process is writing"


def menu_writer_text(record: LeaseHolder | None) -> str:
    """Who is writing, in the few words the main menu has room for (0.9.13)."""

    if record is None:
        return short.NAV_OTHER_WRITES()
    if record.kind in {_API_SERVER_KIND, _MCP_SERVER_KIND}:
        return short.NAV_SERVER_WRITES()
    if record.kind != DESKTOP_WRITER_KIND:
        return short.NAV_OTHER_WRITES()
    import socket

    here = record.host.casefold() == socket.gethostname().casefold()
    return short.NAV_WINDOW_WRITES() if here else short.NAV_COMPUTER_WRITES()


def read_only_details(holder: str | None) -> str:
    """What Show details unfolds: the holder's process, id and computer, and recovery."""

    return words.WINDOW_WRITER(holder=holder) if holder else words.WINDOW_OTHER()


def read_only_notice(holder: str | None, record: LeaseHolder | None = None) -> tuple[str, str]:
    """The read-only banner's words for a desktop that started read-only (title, message).

    0.8.x (unreleased; part Y): the title says plainly who is writing; the process number, the
    holder id and the computer name are in the details (after the first paragraph, which the
    banner folds under Show details)."""

    return (
        read_only_title(record),
        f"This window is read-only. {READ_ONLY_SUMMARY}\n\n{read_only_details(holder)}",
    )


def _start_recovery_thread(target: Callable[[], None]) -> None:
    # The active family can still be finishing a journaled change when the window closes.
    threading.Thread(target=target, name="mp3-cleaner-desktop-recovery", daemon=False).start()
