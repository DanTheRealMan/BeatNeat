"""Hand writing to the automation server (0.8.59).

One BeatNeat process writes the library database at a time (``db/writer_lease.py``). A
read-only desktop window can take writing over from the automation API server ("Take over
writing…", ``ui/writer_takeover.py``), but until 0.8.59 a window that wrote could not hand it to
a server started beside it: the server stayed read-only until the window closed.

"Hand writing to the server…" (the top bar's writer chip and Settings > Automation > Automation
access) is offered while this window writes and a read-only automation API server runs on this
computer and answers (``find_waiting_server``, a background task: the server's published
connection and token files are checked as for the server-backed tools,
``automation/desktop_server.py``). The window (``ui/writer_lease_controller.py``):

1. checks that nothing writes here now: a running job, a write, an Undo, and (0.9.11) any other
   change of a file or run of this window that writes. When something does, it
   offers to wait for it (with its progress) or to cancel; nothing changes either way;
2. drains what is queued here: queued Review Applies and a queued Plex update start and finish,
   and the interface positions waiting for their save delay are saved;
3. stops starting changes (``DesktopWriter.begin_handover``) and, on a background thread
   (``hand_writing_to_server``), lets go of writing (``release_for_handover``); 0.9.11: when a
   change turns out to run still and does not end in time, the window keeps writing and says so;
4. asks the server to take writing at once (``system.take_writing``; without it the server
   would take it by itself at its next heartbeat, within about 20 s);
5. checks, reading the database without writing, that the server's own process writes now;
6. ends the hand-over: the window is read-only, and the tools that run on the server go through
   it (the 0.8.56-0.8.57 server-backed actions).

When the server has not taken writing within ``HANDOVER_TIMEOUT_SECONDS``, the window takes it
back (``DesktopWriter.take_back``: it checks for interrupted work first, as every later start of
writing does) and says so. When another process took it in between, the window says which one.
When neither the server nor the window could take it, the window says that nothing writes now and
what happens next. No ending leaves writing unexplained.
"""

from __future__ import annotations

import os
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final, Literal, Protocol

from beatneat.automation.desktop_server import (
    API_SERVER_KIND,
    DesktopServerRefused,
    DesktopServerUnavailable,
    PublishedServer,
    WaitingServer,
    check_handover,
    read_publication,
)
from beatneat.automation.desktop_versions import version_refusal
from beatneat.config import UserSettings
from beatneat.db.writer_lease import LeaseHolder, _process_exists
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND

HAND_OVER_TEXT: Final = "Hand writing to the server…"
HANDED_OVER_TITLE: Final = "The server is writing now"
# How long the server has to take writing once this window let go of it, then the window takes
# it back. It covers one heartbeat of a server that cannot be asked (about 20 s).
HANDOVER_TIMEOUT_SECONDS: Final = 30.0
# How long the server is asked to keep trying in its own request.
TAKE_REQUEST_WAIT_SECONDS: Final = 5.0
# After it took writing: how long the window waits for its check for interrupted work.
READY_WAIT_SECONDS: Final = 30.0
POLL_SECONDS: Final = 0.25
TAKE_BACK_ATTEMPTS: Final = 3

HandoverStage = Literal["releasing", "asking", "verifying", "starting", "taking_back"]
HANDOVER_STAGES: Final[tuple[HandoverStage, ...]] = (
    "releasing",
    "asking",
    "verifying",
    "starting",
    "taking_back",
)
HandoverResult = Literal["handed_over", "taken_back", "held_by_other", "no_writer", "not_started"]


class HandoverClient(Protocol):
    """What the hand-over asks of the waiting server (``WaitingServer``; fakes in tests)."""

    def status(self) -> dict[str, Any]: ...

    def take_writing(self, *, wait_seconds: float = 0.0) -> dict[str, Any]: ...


class HandoverWriter(Protocol):
    """What the hand-over uses of ``DesktopWriter``."""

    @property
    def lease_holder_id(self) -> str | None: ...

    def release_for_handover(self) -> bool | None: ...

    def observe_holder(self) -> LeaseHolder | None: ...

    def end_handover(self) -> None: ...

    def take_back(self) -> bool: ...


@dataclass(frozen=True, slots=True)
class WaitingServerFound:
    """A read-only automation API server on this computer that answers (it can take writing)."""

    pid: int
    url: str
    client: HandoverClient
    write_refusal: str = ""

    def same_server(self, other: WaitingServerFound | None) -> bool:
        return other is not None and other.pid == self.pid and other.url == self.url


@dataclass(frozen=True, slots=True)
class HandoverOutcome:
    result: HandoverResult
    title: str
    message: str
    # The server is still checking for interrupted work (it writes, but its first change waits).
    server_starting: bool = False

    @property
    def handed_over(self) -> bool:
        return self.result == "handed_over"

    @property
    def warning(self) -> bool:
        return self.result in {"held_by_other", "no_writer"}


def find_waiting_server(
    settings: UserSettings,
    *,
    read: Callable[[UserSettings], PublishedServer] = read_publication,
    connect: Callable[[PublishedServer], HandoverClient] = WaitingServer,
    process_exists: Callable[[int], bool] = _process_exists,
    own_pid: int | None = None,
) -> WaitingServerFound | None:
    """The read-only automation API server this window may hand writing to, or ``None``.

    Runs off the GUI thread (it reads the published files and asks the server). ``None`` when no
    server published its connection here, the file is left by a process that has ended, the
    server does not answer as that process, or the server is not read-only (draining, or
    writing already).
    """

    try:
        published = read(settings)
    except DesktopServerUnavailable:
        return None
    if published.pid == (os.getpid() if own_pid is None else own_pid):
        return None
    if not process_exists(published.pid):
        return None
    client = connect(published)
    try:
        status = client.status()
    except DesktopServerUnavailable:
        return None
    process = status.get("process")
    if not isinstance(process, dict) or process.get("pid") != published.pid:
        return None
    writer = status.get("writer")
    if not isinstance(writer, dict) or writer.get("state") != "read_only":
        return None
    return WaitingServerFound(
        published.pid, published.url, client, version_refusal(status.get("application_version"))
    )


def is_server_holder(record: LeaseHolder | None, server: WaitingServerFound) -> bool:
    """Whether ``record`` is that server's own process writing on this computer."""

    return (
        record is not None
        and record.kind == API_SERVER_KIND
        and record.process_id == server.pid
        and record.host.casefold() == socket.gethostname().casefold()
    )


def hand_writing_to_server(
    writer: HandoverWriter,
    server: WaitingServerFound,
    *,
    progress: Callable[[HandoverStage, str], None] = lambda _stage, _text: None,
    timeout_seconds: float = HANDOVER_TIMEOUT_SECONDS,
    ready_wait_seconds: float = READY_WAIT_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> HandoverOutcome:
    """Let go of writing, have the server take it, verify; take it back when it does not.

    Runs on a background thread, after ``DesktopWriter.begin_handover`` (the window checked
    that nothing writes here). Every ending is explained (see the module).
    """

    # The server can change while the user confirms or waits for local work.
    try:
        check_handover(server.client.status(), server.pid)
    except DesktopServerUnavailable as error:
        writer.end_handover()
        return HandoverOutcome("not_started", "This window keeps writing", str(error))
    own = writer.lease_holder_id
    progress("releasing", "letting go of writing here")
    if writer.release_for_handover() is False:
        writer.end_handover()
        return HandoverOutcome(
            "not_started",
            "This window keeps writing",
            "A change here has not ended yet, so writing was not handed over. Try again once it "
            "has finished.",
        )
    deadline = clock() + max(0.0, timeout_seconds)
    progress("asking", "asking the background server to take writing")
    problem: str | None = None
    try:
        answer = server.client.take_writing(
            wait_seconds=min(TAKE_REQUEST_WAIT_SECONDS, max(0.0, timeout_seconds))
        )
    except DesktopServerRefused as exc:
        problem = (
            "it does not offer taking writing: an older version"
            if exc.status in {404, 405}
            else f"it refused the request (HTTP {exc.status})"
        )
        answer = {}
    except DesktopServerUnavailable:
        problem = "it did not answer"
        answer = {}
    if answer.get("taken") is False and problem is None:
        problem = "it answered that it could not take writing"
    progress("verifying", "checking that the background server writes now")
    record = _wait_for_writer(writer, server, own, deadline, sleep=sleep, clock=clock)
    if is_server_holder(record, server):
        writer.end_handover()
        return _handed_over(server, ready_wait_seconds, progress, sleep=sleep, clock=clock)
    if record is not None and record.holder != own:
        writer.end_handover()
        return _held_by_other(record)
    progress("taking_back", "the background server did not take writing; taking it back")
    for attempt in range(TAKE_BACK_ATTEMPTS):
        if writer.take_back():
            return _taken_back(timeout_seconds, problem)
        record = writer.observe_holder()
        if is_server_holder(record, server):
            # It took writing just after the wait ended.
            return _handed_over(server, ready_wait_seconds, progress, sleep=sleep, clock=clock)
        if record is not None and record.holder != own:
            return _held_by_other(record)
        if attempt + 1 < TAKE_BACK_ATTEMPTS:
            sleep(1.0)
    return HandoverOutcome(
        "no_writer",
        "Nothing is writing now",
        "The background server did not take writing"
        + (f" ({problem})" if problem else "")
        + ", and this window could not take it back (the database did not answer). Nothing "
        "changes the library until something writes again: the server takes writing by itself "
        "within about 20 seconds, and the next change made here takes it back.",
    )


def failed_handover(
    writer: HandoverWriter, server: WaitingServerFound, error: BaseException
) -> HandoverOutcome:
    """The hand-over raised: take writing back, or say who writes (never left unexplained)."""

    name = type(error).__name__
    try:
        taken = writer.take_back()
    except Exception:
        taken = False
    if taken:
        return HandoverOutcome(
            "taken_back",
            "This window is writing again",
            f"The hand-over failed ({name}), so this window took writing back. It checks for "
            "interrupted work first and then accepts changes again. The server stays read-only.",
        )
    try:
        record = writer.observe_holder()
    except Exception:
        record = None
    if is_server_holder(record, server):
        return HandoverOutcome(
            "handed_over",
            HANDED_OVER_TITLE,
            f"The hand-over reported a problem ({name}), but the background server on this "
            "computer writes the library database now, and this window is read-only.",
        )
    if record is not None and record.holder != writer.lease_holder_id:
        return _held_by_other(record)
    return HandoverOutcome(
        "no_writer",
        "Nothing is writing now",
        f"The hand-over failed ({name}) and this window could not take writing back. Nothing "
        "changes the library until something writes again: the server takes writing by itself "
        "within about 20 seconds, and the next change made here takes it back.",
    )


def _wait_for_writer(
    writer: HandoverWriter,
    server: WaitingServerFound,
    own: str | None,
    deadline: float,
    *,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
) -> LeaseHolder | None:
    """Read who writes until it is the server, another process, or the deadline passes."""

    while True:
        record = writer.observe_holder()
        if is_server_holder(record, server) or (record is not None and record.holder != own):
            return record
        if clock() >= deadline:
            return record
        sleep(POLL_SECONDS)


def _handed_over(
    server: WaitingServerFound,
    ready_wait_seconds: float,
    progress: Callable[[HandoverStage, str], None],
    *,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
) -> HandoverOutcome:
    progress("starting", "the background server writes now; it checks for interrupted work first")
    deadline = clock() + max(0.0, ready_wait_seconds)
    ready = False
    while True:
        try:
            status = server.client.status()
        except DesktopServerUnavailable:
            status = {}
        accepted = status.get("ready")
        if isinstance(accepted, dict) and accepted.get("writes") is True:
            ready = True
            break
        if clock() >= deadline:
            break
        sleep(POLL_SECONDS * 2)
    message = (
        "The background server on this computer writes the library database now, and this "
        "window is read-only. Changes that can run on the server go through it; the others wait "
        "until this window writes again (Take over writing… in the top bar)."
    )
    if not ready:
        message += (
            " The server is still checking for interrupted work, so its first change waits a "
            "moment."
        )
    return HandoverOutcome("handed_over", HANDED_OVER_TITLE, message, server_starting=not ready)


def _taken_back(timeout_seconds: float, problem: str | None) -> HandoverOutcome:
    seconds = max(1, round(timeout_seconds))
    return HandoverOutcome(
        "taken_back",
        "This window is writing again",
        f"The background server did not take writing within {seconds} "
        f"second{'' if seconds == 1 else 's'}"
        + (f" ({problem})" if problem else "")
        + ", so this window took it back. It checks for interrupted work first and then accepts "
        "changes again. The server stays read-only.",
    )


def _held_by_other(record: LeaseHolder) -> HandoverOutcome:
    who = writer_name(record)
    return HandoverOutcome(
        "held_by_other",
        "Another process is writing",
        f"While this window handed writing over, {who} took it first. This window is "
        f"read-only, and so is the background server, until {who} stops.",
    )


def writer_name(record: LeaseHolder | None) -> str:
    """Who writes, in plain words ("the MCP server on this computer")."""

    if record is None:
        return "another BeatNeat process"
    here = record.host.casefold() == socket.gethostname().casefold()
    where = "on this computer" if here else "on another computer"
    if record.kind == API_SERVER_KIND:
        return f"the background server {where}"
    if record.kind == "automation MCP server":
        return f"the MCP server {where}"
    if record.kind == DESKTOP_WRITER_KIND:
        return "another BeatNeat window" if here else "BeatNeat on another computer"
    return "another BeatNeat process"


def confirmation_text() -> str:
    """What the confirmation says before anything changes."""

    return (
        "The background server on this computer is running read-only, because this window "
        "writes the library database. Hand writing to it?\n\n"
        "• This window first waits until nothing runs here, then stops starting changes.\n"
        "• The server takes writing and checks for interrupted work first.\n"
        "• This window becomes read-only. Changes that can run on the server go through it; "
        "Take over writing… brings writing back here.\n\n"
        f"If the server has not taken writing within {round(HANDOVER_TIMEOUT_SECONDS)} seconds, "
        "this window takes it back and says so."
    )
