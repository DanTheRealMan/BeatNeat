"""The desktop's authenticated client for the automation server holding its writer lease.

0.8.59: ``read_publication`` checks the local server's published connection (shared with
``DesktopServer.connect``), and ``WaitingServer`` is the client of a read-only server the desktop
hands writing to (``ui/writer_handover.py``).

0.8.62: ``FollowedRuns`` (``FOLLOWED_RUNS``) knows every server run this desktop started or
continued and has not seen end, whichever page, menu or dialog started it: ``DesktopServer``'s
``submit`` and ``resume`` add a run, and every run document it reads afterwards updates or
removes it. Closing the window applies the setting "When you close the window during a server
job" to them (``ui/close_policy.py``): keep them running, or pause each one there
(``DesktopServer.pause_for_close``, with a short timeout).
"""

from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import re
import socket
import sys
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote, urlsplit

from beatneat import __version__
from beatneat.application.system_errors import names_a_file
from beatneat.automation.access import (
    CONNECTION_SCHEMA,
    connection_file_path,
    file_is_user_only,
    read_token_file,
    token_file_path,
)
from beatneat.automation.desktop_versions import (
    COMPATIBLE_READS,
    DESKTOP_TOOL_REQUESTS,
    DESKTOP_VERSION_HEADER,
    version_refusal,
)
from beatneat.automation.drain_client import DrainTarget
from beatneat.automation.runs_client import TERMINAL, RunsClient
from beatneat.config import UserSettings
from beatneat.data_folders import verify_file_location
from beatneat.db.writer_lease import LeaseHolder, live_holder_record
from beatneat.loopback_http import require_peer
from beatneat.security import is_sensitive_key

API_SERVER_KIND: Final = "automation API server"
DESKTOP_WRITER_HEADER: Final = "X-BeatNeat-Desktop-Writer"
PREVIOUS_WRITER_HEADER: Final = "X-MP3-Cleaner-Desktop-Writer"
SERVER_MODE_LABEL: Final = "Running on the background server"
LONG_PREVIEW_TIMEOUT_SECONDS: Final = 15 * 60.0
_RUN_RECONNECT_SECONDS: Final = 60.0
_RUN_RETRY_INTERVAL_SECONDS: Final = 1.0
_RUN_DISCONNECTED: Final = (
    "Connection lost. The server may still be working. Checking the server again…"
)
_RUN_UNCONFIRMED: Final = (
    "The background server may still be working on it. Check Activity before trying it again."
)
_REVIEW_RUN_DISCONNECTED: Final = "Connection lost. Checking the exact Review request again…"
_REVIEW_SERVER_UPDATE: Final = (
    "Update the background server to use this Review action. "
    "You can keep reviewing and apply later from the window that holds writing."
)
_TOOL_SERVER_UPDATE: Final = "Update the background server to use this tool."
_REVIEW_RUN_UNCONFIRMED: Final = (
    "The background server could not be reached to confirm this Review request. "
    "Check Activity before trying it again."
)
_RESPONSE_LIMIT: Final = 32 * 1024 * 1024


# 0.8.62: a closing window waits at most this long for the server to answer each Pause.
CLOSE_PAUSE_TIMEOUT_SECONDS: Final = 3.0
_ACTIVE_RUN_STATUSES: Final = frozenset({"queued", "running"})


@dataclass(frozen=True, slots=True)
class FollowedRun:
    """One server run this desktop started or continued, as last read (0.8.62)."""

    client: DesktopServer
    run_id: str
    operation: str
    # Its document offered Pause the last time it was read (None: not known yet).
    can_pause: bool | None


class FollowedRuns:
    """The server runs this desktop started or continued and has not seen end (see the
    module). Thread-safe: runs are followed from worker threads, the window reads them on
    close."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._runs: dict[str, FollowedRun] = {}

    def follow(self, client: DesktopServer, document: Mapping[str, Any]) -> None:
        """A run this desktop just submitted or continued (its first document)."""

        run_id = document.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            return
        with self._lock:
            self._runs[run_id] = FollowedRun(
                client, run_id, str(document.get("operation") or ""), _offers_pause(document)
            )
        self.seen(document)

    def seen(self, document: Mapping[str, Any]) -> None:
        """A document of a run: one that ended (or paused) is no longer followed."""

        run_id = document.get("run_id")
        if not isinstance(run_id, str):
            return
        with self._lock:
            known = self._runs.get(run_id)
            if known is None:
                return
            status = document.get("status")
            if isinstance(status, str) and status not in _ACTIVE_RUN_STATUSES:
                del self._runs[run_id]
                return
            offers = _offers_pause(document)
            self._runs[run_id] = FollowedRun(
                known.client,
                run_id,
                str(document.get("operation") or known.operation),
                known.can_pause if offers is None else offers,
            )

    def forget(self, run_id: str) -> None:
        with self._lock:
            self._runs.pop(run_id, None)

    def runs(self) -> tuple[FollowedRun, ...]:
        with self._lock:
            return tuple(self._runs.values())

    def clear(self) -> None:
        with self._lock:
            self._runs.clear()


def _offers_pause(document: Mapping[str, Any]) -> bool | None:
    controls = document.get("controls")
    if not isinstance(controls, Mapping) or "pause" not in controls:
        return None
    return bool(controls.get("pause"))


# The one list of this desktop process's server runs (a desktop runs one window).
FOLLOWED_RUNS: Final = FollowedRuns()


class DesktopServerUnavailable(RuntimeError):
    """The desktop could not securely route that request to the writer."""

    # Only a verified busy response can report recovery before writes are admitted.
    recovery: Mapping[str, Any] | None = None


class DesktopWriterChanged(DesktopServerUnavailable):
    """The process that accepted the preview no longer owns writing."""

    worker_failure_code = "writer_changed"


CONTINUED_ELSEWHERE: Final = (
    "This paused job was already continued elsewhere (Home's Running and next or another "
    "window), so it was not started again here."
)


class RunContinuedElsewhere(ValueError):
    """0.8.62: a Continue that another client won first (the server's single-winner Continue
    answered ``already_continued``)."""


class DesktopVersionMismatch(DesktopServerUnavailable):
    """The desktop and the answering server cannot make changes together."""


class DesktopServerDisconnected(DesktopServerUnavailable):
    """No usable transport response was received, so a submitted call may have run."""


class DesktopRunUnconfirmed(DesktopServerUnavailable):
    """A submitted run's outcome could not be confirmed by the connected writer."""


class DesktopRequestNeverArrived(ValueError):
    """The server says that it never got this request, and refuses it from now on (0.9.10)."""


class DesktopServerRefused(DesktopServerUnavailable):
    """The server answered with an HTTP error status (0.8.59: ``status`` is kept)."""

    def __init__(self, message: str, *, status: int) -> None:
        super().__init__(message)
        self.status = status


def writer_binding(holder: str) -> str:
    """A non-secret identity for one acquisition, including across PID reuse."""

    return hashlib.sha256(holder.encode("utf-8")).hexdigest()


def held_server_binding(lease: object | None) -> str | None:
    holder = getattr(lease, "holder", None)
    if (
        getattr(lease, "kind", None) == API_SERVER_KIND
        and getattr(lease, "held", False) is True
        and isinstance(holder, str)
        and holder
    ):
        return writer_binding(holder)
    return None


def local_api_holder(holder: LeaseHolder | None) -> bool:
    """Only the automation API lease on this machine is reachable by this client."""

    return (
        holder is not None
        and holder.kind == API_SERVER_KIND
        and holder.host == socket.gethostname()
        and holder.process_id is not None
        and holder.process_id > 0
    )


def _older_server_refusal(run: Mapping[str, Any]) -> bool:
    """T0971: whether a failed server run is a refusal before any work from a server before
    0.8.60 (which stored it as failed). A current server shows such a run ``refused``; its failed
    run with a refusal-shaped error refused after the work began, and stays failed. Only reliable
    evidence counts: the first segment, no stop reason, no progress report, no position, no
    finished item and not a continuation."""

    error = run.get("error")
    progress = run.get("progress")
    if (
        run.get("status") != "failed"
        or not isinstance(error, Mapping)
        or error.get("error") != "refused"
        or not isinstance(progress, Mapping)
    ):
        return False

    def zero(value: object) -> bool:
        return type(value) is int and value == 0

    return (
        type(run.get("segment")) is int
        and run.get("segment") == 1
        and run.get("stop_reason") is None
        and zero(progress.get("events"))
        and zero(progress.get("items_completed"))
        and zero(progress.get("items_failed"))
        and progress.get("position") is None
        and progress.get("resumed_from") is None
    )


def _valid_publication(path: Path, *, size_limit: int) -> bool:
    return (
        not path.is_symlink()
        and path.is_file()
        and path.stat().st_size <= size_limit
        and file_is_user_only(path)
    )


def _published_endpoint(document: Mapping[str, Any]) -> tuple[str, int]:
    raw_url = document.get("url")
    if not isinstance(raw_url, str) or any(char.isspace() for char in raw_url):
        raise ValueError
    url = urlsplit(raw_url)
    if (
        url.scheme != "http"
        or url.hostname is None
        or url.port is None
        or url.port <= 0
        or url.username is not None
        or url.password is not None
        or url.path not in {"", "/"}
        or url.query
        or url.fragment
    ):
        raise ValueError
    # Avoid name lookup, even when the server was launched with "localhost".
    address = ipaddress.ip_address("127.0.0.1" if url.hostname == "localhost" else url.hostname)
    if not address.is_loopback:
        raise ValueError
    return str(address), url.port


@dataclass(frozen=True, slots=True)
class PublishedServer:
    """The local automation API server's published connection, checked (0.8.59).

    ``access`` is its full-access token, read from the user-only token file; it is never shown.
    """

    pid: int
    endpoint: tuple[str, int]
    access: str = field(repr=False)

    @property
    def url(self) -> str:
        host, port = self.endpoint
        return f"http://{f'[{host}]' if ':' in host else host}:{port}"


def read_publication(settings: UserSettings, *, for_call: bool = False) -> PublishedServer:
    """The connection and token files the local API server published, or why not.

    Both must be plain files only this user can read; the address must be a loopback one and the
    token file the one these settings name. Raises ``DesktopServerUnavailable`` otherwise.
    """

    try:
        publication = connection_file_path(settings)
        verify_file_location(publication)
        if not _valid_publication(publication, size_limit=16 * 1024):
            raise ValueError
        document = json.loads(publication.read_text(encoding="utf-8"))
        if (
            not isinstance(document, dict)
            or document.get("schema") != CONNECTION_SCHEMA
            or type(document.get("pid")) is not int
            or document["pid"] <= 0
        ):
            raise ValueError
        endpoint = _published_endpoint(document)
        token_path = token_file_path(settings)
        published_token = document.get("token_file")
        if (
            not settings.automation_token_file_enabled
            or not isinstance(published_token, str)
            or Path(published_token).absolute() != token_path.absolute()
            or not _valid_publication(token_path, size_limit=4096)
        ):
            raise ValueError
        access: str | None
        if for_call:
            from beatneat.automation.drain_client import resolve_target

            access = resolve_target(connection_file=publication, checked_publication=document).token
        else:
            access = read_token_file(token_path)
        if access is None or not access.isascii() or not access.isprintable():
            raise ValueError
    except (OSError, ValueError):
        raise DesktopServerUnavailable(
            "The local background server's published connection is unavailable. "
            "Check that the server is running and publishes full API access."
        ) from None
    return PublishedServer(int(document["pid"]), endpoint, access)


class DesktopServer(RunsClient):
    """Calls operation and run routes on one verified local writer."""

    def __init__(
        self, database: Path, holder: LeaseHolder, endpoint: tuple[str, int], access: str
    ) -> None:
        host, port = endpoint
        url_host = f"[{host}]" if ":" in host else host
        super().__init__(DrainTarget(f"http://{url_host}:{port}", access, "token_file"))
        self._database = database
        self._holder = holder
        self._endpoint = endpoint
        self._binding = writer_binding(holder.holder)
        # Only a successful busy probe can enable changes through this client.
        self.write_refusal = version_refusal(None)
        self.recovery: Mapping[str, Any] | None = None
        self._review_settings: UserSettings | None = None
        self._review_acquisition: int | None = None
        # 0.8.62: where the runs this client starts or continues are followed.
        self.followed: FollowedRuns = FOLLOWED_RUNS

    @classmethod
    def connect(
        cls,
        database: Path,
        holder: LeaseHolder,
        settings: UserSettings,
        *,
        status_only: bool = False,
        for_call: bool = False,
    ) -> DesktopServer:
        if not local_api_holder(holder) or live_holder_record(database) != holder:
            raise DesktopServerUnavailable(
                "The local background server no longer holds the database writer lease."
            )
        published = read_publication(settings, for_call=for_call)
        if published.pid != holder.process_id:
            raise DesktopServerUnavailable(
                "The local background server's published connection is unavailable. "
                "Check that the server is running and publishes full API access."
            )
        client = cls(database, holder, published.endpoint, published.access)
        status = client._request("GET", "/v1/status/busy")
        process = status.get("process")
        if (
            status.get("desktop_writer_binding") != client._binding
            or not isinstance(process, dict)
            or process.get("pid") != holder.process_id
        ):
            raise DesktopServerUnavailable(
                "The answering background server did not verify the database writer lease."
            )
        client.write_refusal = version_refusal(status.get("application_version"))
        writer = status.get("writer")
        recovery = writer.get("recovery") if isinstance(writer, dict) else None
        if isinstance(recovery, dict):
            client.recovery = recovery
        ready = status.get("ready")
        if not status_only and (not isinstance(ready, dict) or ready.get("writes") is not True):
            refusal = (
                DesktopVersionMismatch(client.write_refusal)
                if client.write_refusal
                else DesktopServerUnavailable(
                    "The local background server cannot accept writes right now."
                )
            )
            refusal.recovery = client.recovery
            raise refusal
        client._review_settings = settings
        acquisition = status.get("desktop_review_acquisition")
        if type(acquisition) is int:
            client._review_acquisition = acquisition
        return client

    def call(
        self, operation: str, arguments: Mapping[str, Any], *, timeout: float | None = None
    ) -> dict[str, Any]:
        path = f"/v1/operations/{quote(operation, safe='')}"
        body = {"arguments": dict(arguments)}
        if timeout is None:
            return self._request("POST", path, body)
        return self._request("POST", path, body, timeout=timeout)

    # 0.8.62: every run this client starts or continues is followed until it is seen to end
    # (``FollowedRuns``), so closing the window can apply its setting to it.
    def submit(self, operation: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        document = super().submit(operation, arguments)
        self.followed.follow(self, {"operation": operation, **document})
        return document

    def review_request_blocker(self) -> str | None:
        """Whether this connection can accept a confirmed Review run."""

        return _REVIEW_SERVER_UPDATE if self._review_acquisition is None else None

    def _submit_review_request(
        self,
        operation: str,
        arguments: Mapping[str, Any],
        progress: Callable[[int, int, str], None],
        keep_waiting: Callable[[], bool],
        request_id: str | None = None,
    ) -> dict[str, Any]:
        from uuid import uuid4

        tool = operation in DESKTOP_TOOL_REQUESTS
        update = _TOOL_SERVER_UPDATE if tool else _REVIEW_SERVER_UPDATE
        acquisition = self._review_acquisition
        if acquisition is None:
            raise ValueError(update)
        request_id = request_id or uuid4().hex
        try:
            admitted = self._request(
                "POST",
                f"/v1/desktop/review/requests/{request_id}",
                {
                    "operation": operation,
                    "arguments": dict(arguments),
                    "writer_acquisition": acquisition,
                },
            )
            # Never follow or pause somebody else's run on an unrelated reply.
            if admitted.get("run_id") == request_id:
                return admitted
        except DesktopServerRefused as error:
            if error.status in {404, 405}:
                raise ValueError(update) from error
            # A server error may follow admission. Look up this ID without another POST.
            if not 500 <= error.status < 600:
                raise
        except DesktopServerDisconnected:
            pass

        def find() -> dict[str, Any]:
            found = self._review_request_status(request_id)
            if found.get("request_state") == "never_arrived":
                raise DesktopRequestNeverArrived(
                    "The background server never got this request. Nothing was changed."
                    if tool
                    else "The Review request never arrived. Open a fresh preview."
                )
            if found.get("request_state") != "started" or found.get("run_id") != request_id:
                if tool:  # not a refusal: nobody knows what became of this one
                    raise DesktopRunUnconfirmed(_RUN_UNCONFIRMED)
                raise ValueError("The server returned a different Review request.")
            return found

        return self._reconnect_run(find, progress, keep_waiting, review=not tool)

    def _review_request_status(self, request_id: str) -> dict[str, Any]:
        path = f"/v1/desktop/review/requests/{request_id}"
        try:
            return self._request("GET", path)
        except DesktopServerUnavailable as failure:
            replacement = live_holder_record(self._database)
            if replacement == self._holder:
                raise
            if replacement is None or self._review_settings is None:
                raise DesktopServerDisconnected(str(failure)) from failure
            try:
                reader = self.connect(
                    self._database, replacement, self._review_settings, status_only=True
                )
            except DesktopServerUnavailable as error:
                raise DesktopServerDisconnected(str(error)) from error
            return reader._request("GET", path)

    def resume(self, run_id: str, arguments: Mapping[str, Any] | None) -> dict[str, Any]:
        document = super().resume(run_id, arguments)
        self.followed.follow(self, document)
        return document

    def get(
        self,
        run_id: str,
        *,
        items_offset: int = 0,
        items_limit: int = 100,
        wait_seconds: float = 0.0,
    ) -> dict[str, Any]:
        document = super().get(
            run_id, items_offset=items_offset, items_limit=items_limit, wait_seconds=wait_seconds
        )
        self.followed.seen(document)
        return document

    def control(
        self, run_id: str, action: str, *, paused_segment: int | None = None
    ) -> dict[str, Any]:
        document = super().control(run_id, action, paused_segment=paused_segment)
        self.followed.seen(document)
        return document

    def pause_for_close(
        self, run_id: str, *, timeout: float = CLOSE_PAUSE_TIMEOUT_SECONDS
    ) -> dict[str, Any]:
        """The window is closing with "Pause it" (0.8.62): ask the server to pause ``run_id``
        at its next safe point, waiting at most ``timeout`` seconds for its answer."""

        try:
            return self._request(
                "POST",
                f"/v1/operations/runs/{quote(run_id, safe='')}/pause",
                {},
                timeout=timeout,
            )
        finally:
            self.followed.forget(run_id)

    def cancel_paused_segment(self, run_id: str, paused: Mapping[str, Any]) -> dict[str, Any]:
        """0.8.62 (round 4): Cancel exactly the paused segment ``paused`` shows (the server's
        ``paused_segment`` guard): a segment another client continued meanwhile is never
        cancelled. Returns the run as it is now: read again when the server refused, and the
        paused document itself when the server could not be reached (it stays paused)."""

        segment = paused.get("segment")
        try:
            return self.control(
                run_id, "cancel", paused_segment=segment if type(segment) is int else None
            )
        except DesktopServerRefused:
            try:
                return self.get(run_id, items_limit=0)
            except DesktopServerUnavailable:
                return dict(paused)
        except DesktopServerUnavailable:
            return dict(paused)

    def run_operation(
        self,
        operation: str,
        arguments: Mapping[str, Any],
        *,
        progress: Callable[[int, int, str], None],
        control: Callable[[], str | None] = lambda: None,
        resume_id: str | None = None,
        on_run: Callable[[str], None] | None = None,
        follow_continued: bool = True,
        on_document: Callable[[Mapping[str, Any]], None] | None = None,
        reconnect_while: Callable[[], bool] | None = None,
        identified_review: bool = False,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Follow a single server run without re-submitting requests on a network error.

        With ``reconnect_while``, retry reads of the exact run through a transport interruption.
        If the submit response was lost, identify the one new run with identical arguments.
        Closing the follower stops its reads while the server keeps the submitted run.
        With ``identified_review`` the run is named before it is sent (``request_id``, or a new
        id), so a lost answer is looked for by that name alone. 0.9.10: also for a tool
        (``DESKTOP_TOOL_REQUESTS``).

        0.8.62: ``on_run`` is told the run's id once it is submitted or continued (the track
        menu keeps it on disk if closing the window pauses the run), and ``on_document`` every
        run document read (its segment). With ``follow_continued`` False, a Continue the server
        answers ``already_continued`` (another client continued the run first) raises
        ``RunContinuedElsewhere`` instead of following that run.

        0.8.62 (round 4): a Cancel asked while a Pause was on its way (``control`` answers
        "cancel" once the run is paused) is sent against that paused segment before returning,
        never lost; the answer says whether the server cancelled the run
        (``desktop_cancelled``) and which segment paused (``desktop_paused_segment``)."""

        if request_id is not None and not identified_review:
            raise RuntimeError("Only an identified request can have a name.")
        if resume_id is not None:
            run = self.resume(resume_id, arguments)
        elif identified_review:
            run = self._submit_review_request(
                operation, arguments, progress, reconnect_while or (lambda: True), request_id
            )
            self.followed.follow(self, {"operation": operation, **run})
        elif reconnect_while is not None:
            run = self._submit_and_recover(operation, arguments, progress, reconnect_while)
        else:
            run = self.submit(operation, arguments)
        if (
            resume_id is not None
            and not follow_continued
            and run.get("outcome") == "already_continued"
        ):
            raise RunContinuedElsewhere(CONTINUED_ELSEWHERE)
        run_id = run.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            raise DesktopServerUnavailable("The background server did not return a run ID.")
        if on_run is not None:
            on_run(run_id)

        about_review = identified_review and operation not in DESKTOP_TOOL_REQUESTS

        def recover() -> dict[str, Any]:
            if not identified_review:
                return self.get(run_id, items_limit=0)
            document = self._review_request_status(run_id)
            if document.get("run_id") != run_id:
                raise DesktopRunUnconfirmed(
                    _REVIEW_RUN_UNCONFIRMED if about_review else _RUN_UNCONFIRMED
                )
            self.followed.seen(document)
            return document

        sent: str | None = None
        while True:
            if reconnect_while is not None and not reconnect_while():
                raise DesktopRunUnconfirmed(
                    _REVIEW_RUN_UNCONFIRMED if about_review else _RUN_UNCONFIRMED
                )
            if on_document is not None:
                on_document(run)
            if run.get("status") not in {"queued", "running"}:
                break
            counters = run.get("progress")
            if isinstance(counters, dict):
                done = counters.get("done") or 0
                total = counters.get("total") or 0
                if isinstance(done, int) and isinstance(total, int):
                    note = counters.get("message") or counters.get("stage")
                    progress(
                        done, total, f"{SERVER_MODE_LABEL} · {note}" if note else SERVER_MODE_LABEL
                    )
            action = control()
            offered = run.get("controls")
            if (
                action is not None
                and action != sent
                and isinstance(offered, dict)
                and offered.get(action)
            ):
                sent = action
                try:
                    run = self.control(run_id, action)
                    continue
                except DesktopServerDisconnected:
                    if reconnect_while is None:
                        raise
                    run = self._reconnect_run(
                        recover, progress, reconnect_while, review=about_review
                    )
                    if run.get("control") != action:
                        sent = None
                    continue
                except DesktopServerUnavailable:
                    if reconnect_while is None:
                        raise
                    # The write can cross its cancellation boundary before the request arrives.
                    # Read the run to learn whether Cancel won.
            try:
                run = self.get(run_id, items_limit=0, wait_seconds=0.75)
            except DesktopServerDisconnected:
                if reconnect_while is None:
                    raise
                run = self._reconnect_run(recover, progress, reconnect_while, review=about_review)
            except DesktopServerUnavailable:
                if reconnect_while is None:
                    raise
                if not identified_review:
                    raise DesktopRunUnconfirmed(_RUN_UNCONFIRMED) from None
                run = self._reconnect_run(recover, progress, reconnect_while, review=about_review)

        if run.get("status") == "paused" and control() == "cancel":
            # 0.8.62 (round 4): a Cancel that waited behind the Pause's answer ends exactly the
            # segment that paused (another client's later segment is never touched).
            run = self.cancel_paused_segment(run_id, run)
            if on_document is not None:
                on_document(run)
        status = run.get("status")
        result = run.get("result")
        if status == "completed" and isinstance(result, dict):
            return result
        if status in {"paused", "cancelled"}:
            segment = run.get("segment")
            return {
                **(result if isinstance(result, dict) else {}),
                "cancelled": True,
                "desktop_cancelled": status == "cancelled",
                "desktop_paused_run_id": run_id if status == "paused" else None,
                "desktop_paused_segment": (
                    segment if status == "paused" and type(segment) is int else None
                ),
            }
        error = run.get("error")
        detail = error.get("detail") if isinstance(error, dict) else None
        if (
            operation == "review.letters.execute"
            and status == "refused"
            and isinstance(detail, dict)
            and detail.get("error") == "letter_repair_changed"
            and type(song_id := detail.get("inventory_id")) is int
            and 0 < song_id < 2**63
        ):
            # Review already has the selected songs. Never use a server-supplied path here.
            from beatneat.automation.tag_editor import LetterRepairChanged

            raise LetterRepairChanged(song_id, "The song or its saved research changed.")
        if identified_review and isinstance(detail, dict) and detail.get("stopped"):
            return detail
        said = error.get("message") if isinstance(error, dict) else None
        target = getattr(self, "_target", None)
        message = _safe_refusal_text(said, target.token if target is not None else "")
        if message is None and (identified_review or names_a_file(said)):
            # A Review refusal names the file it is about. 0.9.12: so do two whole sentences.
            message = _review_refusal_text(said)
        renaming = detail.get("error") if isinstance(detail, dict) else None
        if isinstance(renaming, str) and renaming.startswith("filename_rename_"):
            # 0.9.12: it names the song that stopped it, so its words may hold a path.
            from beatneat.application.filename_rename import FilenameRenameError

            if words := _review_refusal_text(said):
                raise FilenameRenameError(words, code=renaming)
        if status == "refused" or _older_server_refusal(run):
            # 0.8.60: the server's operation refused it before any work, as this window's own
            # call would have: the refusal itself, not "the run ended with status failed". A
            # failed run with a refusal-shaped error after work began stays failed (T0971).
            raise ValueError(message or "The background server refused it; nothing changed.")
        if identified_review and status == "failed" and isinstance(error, dict):
            # A transaction or writer refusal may have no Activity entry. Show its saved
            # reason, keeping unexpected internal errors out of the window.
            refusal = error.get("error") == "refused" or error.get("http_status") in (409, 503)
            if refusal and message:
                raise DesktopServerUnavailable(message)
        reason = str(status) if status in TERMINAL else "unknown"
        # 0.8.65: an operation's own words about why it stopped part-way are shown too.
        refused = isinstance(error, dict) and error.get("error") == "refused"
        why = f" {message}" if refused and message else ""
        raise DesktopServerUnavailable(
            f"The background server run ended with status {reason}.{why} "
            "See Activity for its result."
        )

    def _run_list(self, operation: str) -> tuple[Mapping[str, Any], ...]:
        rows = self.list(operation=operation, limit=500).get("runs")
        if not isinstance(rows, list):
            raise DesktopServerUnavailable("The background server did not return its jobs.")
        return tuple(row for row in rows if isinstance(row, Mapping))

    def _submit_and_recover(
        self,
        operation: str,
        arguments: Mapping[str, Any],
        progress: Callable[[int, int, str], None],
        keep_waiting: Callable[[], bool],
    ) -> dict[str, Any]:
        existing = {row.get("run_id") for row in self._run_list(operation)}
        try:
            return self.submit(operation, arguments)
        except DesktopServerDisconnected:
            pass

        def find() -> dict[str, Any] | None:
            matches: list[dict[str, Any]] = []
            for row in self._run_list(operation):
                run_id = row.get("run_id")
                if isinstance(run_id, str) and run_id not in existing:
                    run = self.get(run_id, items_limit=0)
                    if run.get("operation") == operation and run.get("arguments") == arguments:
                        matches.append(run)
            if len(matches) > 1:
                raise DesktopRunUnconfirmed(_RUN_UNCONFIRMED)
            if not matches:
                return None
            self.followed.follow(self, matches[0])
            return matches[0]

        return self._reconnect_run(find, progress, keep_waiting)

    def _reconnect_run(
        self,
        read: Callable[[], dict[str, Any] | None],
        progress: Callable[[int, int, str], None],
        keep_waiting: Callable[[], bool],
        *,
        review: bool = False,
    ) -> dict[str, Any]:
        progress(0, 0, _REVIEW_RUN_DISCONNECTED if review else _RUN_DISCONNECTED)
        uncertain = _REVIEW_RUN_UNCONFIRMED if review else _RUN_UNCONFIRMED
        deadline = self._clock() + _RUN_RECONNECT_SECONDS
        while keep_waiting() and self._clock() < deadline:
            try:
                if (run := read()) is not None:
                    return run
            except DesktopServerDisconnected:
                pass
            except DesktopServerUnavailable as error:
                raise DesktopRunUnconfirmed(uncertain) from error
            self._sleep(_RUN_RETRY_INTERVAL_SECONDS)
        raise DesktopRunUnconfirmed(uncertain)

    def _request(
        self,
        method: str,
        path: str,
        body: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        if live_holder_record(self._database) != self._holder:
            raise DesktopWriterChanged(
                "The database writer changed. Open a fresh preview before trying again."
            )
        if (
            self.write_refusal
            and method != "GET"
            and not (
                method == "POST"
                and path.startswith("/v1/operations/")
                and path.removeprefix("/v1/operations/") in COMPATIBLE_READS
            )
        ):
            raise DesktopVersionMismatch(self.write_refusal)
        return self._exchange(method, path, body, timeout=timeout)

    def status(self) -> dict[str, Any]:
        """0.9.7: ``GET /v1/status/busy``: what the server runs now, and its capacity checks'
        count of the recovery folder (answered without a database read)."""

        return self._exchange("GET", "/v1/status/busy", timeout=min(self._timeout, 5.0))

    def _exchange(
        self,
        method: str,
        path: str,
        body: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        return _local_exchange(
            self._endpoint,
            self._target.token,
            method,
            path,
            body,
            timeout=self._timeout if timeout is None else timeout,
            binding=self._binding,
        )


def check_handover(status: Mapping[str, Any], pid: int) -> None:
    """Verify the answering process before release and again before asking it to write."""
    process = status.get("process")
    if not isinstance(process, dict) or process.get("pid") != pid:
        raise DesktopServerUnavailable("The waiting background server changed. Try again.")
    if reason := version_refusal(status.get("application_version")):
        raise DesktopVersionMismatch(reason)


class WaitingServer:
    """The local read-only API server a desktop that writes may hand writing to (0.8.59).

    It does not hold the writer lease, so its requests carry no writer binding (the server
    refuses a binding it does not hold). Only its readiness and ``system.take_writing`` are
    called; like ``DesktopServer`` it reads no proxy setting and follows no redirect.
    """

    def __init__(self, published: PublishedServer, *, timeout: float = 15.0) -> None:
        self.published = published
        self._timeout = timeout

    @property
    def pid(self) -> int:
        return self.published.pid

    @property
    def url(self) -> str:
        return self.published.url

    def status(self) -> dict[str, Any]:
        """``GET /v1/status/busy``: what it runs, its writer state, its process."""

        return self._exchange("GET", "/v1/status/busy")

    def take_writing(self, *, wait_seconds: float = 0.0) -> dict[str, Any]:
        """``POST /v1/system/take-writing``: take the writer lease now if it is free."""
        check_handover(self.status(), self.pid)

        return self._exchange(
            "POST", "/v1/system/take-writing", {"wait_seconds": float(wait_seconds)}
        )

    def _exchange(
        self, method: str, path: str, body: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        return _local_exchange(
            self.published.endpoint,
            self.published.access,
            method,
            path,
            body,
            timeout=self._timeout,
            binding=None,
        )


class _LoopbackConnection(http.client.HTTPConnection):
    """An HTTP connection to the local server's address, connected without a name lookup.

    0.8.64: ``HTTPConnection`` connects through ``socket.create_connection``, which asks the
    system's resolver (``getaddrinfo``) first, even for an IP address, and no timeout bounds that
    call. In a Qt test lane a Tools conversion's connect waited there for 127.0.0.1 for more than
    ten minutes. The endpoint is a loopback address (``_published_endpoint``), and a socket
    connects to an address directly, within the connection's timeout."""

    def connect(self) -> None:
        sys.audit("http.client.connect", self, self.host, self.port)
        family = socket.AF_INET6 if ":" in self.host else socket.AF_INET
        connection = socket.socket(family, socket.SOCK_STREAM)
        try:
            if isinstance(self.timeout, (int, float)):
                connection.settimeout(self.timeout)
            connection.connect((self.host, self.port))
            require_peer(connection)
            with suppress(OSError):
                connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except BaseException:
            connection.close()
            raise
        self.sock = connection


_REFUSAL_LIMIT: Final = 16 * 1024
_UNSAFE_REFUSAL = re.compile(
    r"[<>/\\@]|&(?:lt|gt|#\d+);|\b(?:bearer|basic|passwd|secret|credential|token|"
    r"password|cookie|authorization|(?:api|private|client)[ _-]?key)\b|"
    r"[A-Za-z0-9_+.-]{32,}|\b(?:sk|ghp|github_pat)[_-]",
    re.IGNORECASE,
)


def _plain_refusal(response: http.client.HTTPResponse, access: str) -> str | None:
    """Show only bounded plain text. Never copy HTTP errors or validation inputs."""
    if not 400 <= response.status <= 599:
        return None
    try:
        raw = response.read(_REFUSAL_LIMIT + 1)
        if len(raw) > _REFUSAL_LIMIT:
            return None
        document = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, RecursionError, http.client.HTTPException):
        # A refusal remains a refusal, even if the body cannot be read.
        return None
    detail = document.get("detail") if isinstance(document, dict) else None
    message = detail.get("message") if isinstance(detail, dict) else detail
    return _safe_refusal_text(message, access)


def _safe_refusal_text(message: object, access: str) -> str | None:
    """Apply the same limits to an HTTP refusal and a run's refusal document."""
    if (
        not isinstance(message, str)
        or len(message) > 500
        or not message.isprintable()
        or (access and access.casefold() in message.casefold())
        or is_sensitive_key(message)
        or _UNSAFE_REFUSAL.search(message)
    ):
        return None
    return message.strip() or None


def _preview_refusal(response: http.client.HTTPResponse) -> str | None:
    """Just the writer's refusal sentence. Never include a cause or internal diagnostics."""
    try:
        raw = response.read(16_385)
        if len(raw) > 16_384:
            return None
        document = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    detail = document.get("detail") if isinstance(document, dict) else None
    if response.status == 409:
        if not isinstance(detail, dict) or detail.get("error") not in (
            "metadata_mutation_failed",
            "bulk_metadata_mutation_failed",
            "write_refused",
        ):
            return None
        detail = detail.get("message")
    return _review_refusal_text(detail)


def _review_refusal_text(said: object) -> str | None:
    """A Review refusal may hold a path. Never markup, a sign-in or a database statement."""
    if not isinstance(said, str) or not said.isprintable() or len(said) > 2000:
        return None
    if any(marker in said.casefold() for marker in ("<", "bearer ", "authorization:", "[sql:")):
        return None
    return said.strip() or None


def _local_exchange(
    endpoint: tuple[str, int],
    access: str,
    method: str,
    path: str,
    body: Mapping[str, Any] | None,
    *,
    timeout: float,
    binding: str | None,
) -> dict[str, Any]:
    """One authenticated request to the local server; only safe, plain refusals are shown."""

    connection = _LoopbackConnection(*endpoint, timeout=timeout)
    headers = {"Authorization": f"Bearer {access}", "Accept": "application/json"}
    if binding is not None:
        headers[DESKTOP_WRITER_HEADER] = binding
        # A server can be replaced between the version probe and a request.
        # Older servers must still see and verify a bound desktop request.
        headers[PREVIOUS_WRITER_HEADER] = binding
        headers[DESKTOP_VERSION_HEADER] = __version__
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = _json_body(body)
    try:
        # HTTPConnection does not follow redirects or read proxy settings.
        connection.request(method, path, body=data, headers=headers)
        response = connection.getresponse()
        if (
            binding is not None
            and method == "POST"
            and path
            in {
                "/v1/operations/review.apply.preview",
                "/v1/operations/review.apply.bulk_preview",
                "/v1/operations/review.approvals.batch.preview",
            }
            and response.status in (400, 409)
            and (message := _preview_refusal(response))
        ):
            raise DesktopServerRefused(message, status=response.status)
        if response.status == 409:
            raise DesktopServerUnavailable(
                _plain_refusal(response, access)
                or "The background server refused this action. Refresh the current preview."
            )
        if response.status != 200:
            raise DesktopServerRefused(
                _plain_refusal(response, access)
                or f"The background server refused this action (HTTP {response.status}).",
                status=response.status,
            )
        raw = response.read(_RESPONSE_LIMIT + 1)
        if len(raw) > _RESPONSE_LIMIT:
            raise ValueError
        document = json.loads(raw)
        if not isinstance(document, dict):
            raise ValueError
        return document
    except (OSError, ValueError, http.client.HTTPException):
        # Errors can include endpoint-provided text. Keep authenticated diagnostics local.
        raise DesktopServerDisconnected(
            "The background server did not return a usable response. "
            "Check Activity before trying again."
        ) from None
    finally:
        connection.close()


# 0.8.58: a body listing more items than this (a large tag edit's 300,000 tracks) is encoded in
# pieces with short pauses, so the desktop window keeps the interpreter while it is sent.
LARGE_BODY_ITEMS: Final = 2_000
_ENCODE_PAUSE_EVERY: Final = 20_000


def _json_body(body: Mapping[str, Any]) -> bytes:
    """The request body as JSON bytes (in pieces when it lists many items)."""

    arguments = body.get("arguments")
    large = isinstance(arguments, Mapping) and any(
        isinstance(value, list | tuple) and len(value) > LARGE_BODY_ITEMS
        for value in arguments.values()
    )
    if not large:
        return json.dumps(dict(body), allow_nan=False).encode("utf-8")
    pieces: list[str] = []
    for count, piece in enumerate(json.JSONEncoder(allow_nan=False).iterencode(dict(body))):
        pieces.append(piece)
        if count % _ENCODE_PAUSE_EVERY == _ENCODE_PAUSE_EVERY - 1:
            time.sleep(0.001)
    return "".join(pieces).encode("utf-8")
