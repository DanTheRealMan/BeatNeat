"""Plex reads say why Plex did not answer, retry a busy server, and scan less (0.7.58).

Example (read-only): 3 of 65 release-id batches' duplicate-album checks and an
artist-name batch's post-write sync answered "Plex server is unavailable." while Plex's
``/identity`` answered within milliseconds. The cause, reproduced read-only: an exact-path
track query (``file=``) ran past the 10 s timeout while Plex was scanning. Plex's ``file=``
filter is a substring match over every media part (an album folder's path returns all of its
tracks), so each such query costs a scan of the whole library, about 4 s while Plex scans.
"""

from __future__ import annotations

import http.client
import json
from collections.abc import Mapping
from pathlib import PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlparse

import pytest

import beatneat.application.plex_integration as plex
from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    PlexReadRetry,
    PlexReadRetryPolicy,
    PlexUnavailableError,
)

SERVER = "http://192.0.2.10:32400"
ROOT = "/share/Music"


# -- what "unavailable" was ------------------------------------------------------------------


class _Opener:
    def __init__(self, error: BaseException) -> None:
        self.error = error

    def open(self, _request: object, timeout: float) -> object:
        raise self.error


@pytest.mark.parametrize(
    ("error", "cause", "message"),
    [
        (
            URLError(TimeoutError("timed out")),
            "timeout",
            "Plex server is unavailable (no response within 10 s).",
        ),
        (
            TimeoutError("timed out"),
            "timeout",
            "Plex server is unavailable (no response within 10 s).",
        ),
        (
            URLError(ConnectionRefusedError(10061, "refused")),
            "connection_refused",
            "Plex server is unavailable (connection refused).",
        ),
        (
            http.client.RemoteDisconnected("closed"),
            "connection_reset",
            "Plex server is unavailable (connection reset).",
        ),
        (
            http.client.IncompleteRead(b"partial"),
            "incomplete_response",
            "Plex server is unavailable (incomplete response).",
        ),
        (
            URLError(OSError("unreachable")),
            "connection_failed",
            "Plex server is unavailable (connection failed).",
        ),
        (
            HTTPError(f"{SERVER}/", 503, "busy", {}, None),  # type: ignore[arg-type]
            "http_503",
            "Plex rejected the request with HTTP 503.",
        ),
    ],
)
def test_the_transport_names_why_plex_did_not_answer(
    monkeypatch: pytest.MonkeyPatch, error: BaseException, cause: str, message: str
) -> None:
    monkeypatch.setattr(plex, "build_opener", lambda *_handlers: _Opener(error))

    with pytest.raises(PlexUnavailableError) as raised:
        plex._urllib_transport("GET", f"{SERVER}/identity", {}, 10.0, 1024)

    assert raised.value.cause == cause
    assert str(raised.value) == message
    # The write coordinator's markers still classify it as transient.
    assert "unavailable" in message or "http 503" in message.casefold()


def test_a_refused_request_is_not_unavailability(monkeypatch: pytest.MonkeyPatch) -> None:
    error = HTTPError(f"{SERVER}/", 401, "no", {}, None)  # type: ignore[arg-type]
    monkeypatch.setattr(plex, "build_opener", lambda *_handlers: _Opener(error))

    with pytest.raises(PlexIntegrationError) as raised:
        plex._urllib_transport("GET", f"{SERVER}/", {}, 10.0, 1024)

    assert not isinstance(raised.value, PlexUnavailableError)
    assert str(raised.value) == "Plex rejected the request with HTTP 401."


# -- bounded retry of reads ------------------------------------------------------------------


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def __call__(self) -> float:
        return self.now


class _Transport:
    """Fails the first ``failures`` requests (unavailable), then answers ``/identity``."""

    def __init__(self, failures: int, error: PlexIntegrationError | None = None) -> None:
        self.failures = failures
        self.error = error or PlexUnavailableError(
            "Plex server is unavailable (no response within 10 s).", cause="timeout"
        )
        self.requests: list[tuple[str, str]] = []

    def __call__(
        self, method: str, url: str, _headers: Mapping[str, str], _timeout: float, _max: int
    ) -> bytes:
        self.requests.append((method, url))
        if len(self.requests) <= self.failures:
            raise self.error
        return json.dumps({"MediaContainer": {"machineIdentifier": "m", "version": "1"}}).encode()


def _client(transport: _Transport, clock: _Clock, **policy: float) -> PlexClient:
    retry = PlexReadRetry(PlexReadRetryPolicy(**policy), sleep=clock.sleep, clock=clock)  # type: ignore[arg-type]
    return PlexClient(SERVER, token="t", transport=transport, read_retry=retry)


def test_a_busy_read_is_retried_with_backoff_and_reported() -> None:
    clock = _Clock()
    transport = _Transport(failures=2)
    client = _client(transport, clock)

    assert client.status().machine_identifier == "m"

    assert len(transport.requests) == 3
    assert clock.sleeps == [2.0, 4.0]
    retry = client.read_retry
    assert retry is not None
    assert retry.document() == {
        "attempts_per_read": 4,
        "window_seconds": 120.0,
        "reads": 1,
        "requests_sent": 3,
        "retried_reads": 1,
        "recovered_reads": 1,
        "failed_reads": 0,
        "waited_seconds": 6.0,
        "unavailable_causes": {"timeout": 2},
        "window_closed": False,
    }


def test_a_read_gives_up_after_its_attempts_and_says_so() -> None:
    clock = _Clock()
    transport = _Transport(failures=10)
    client = _client(transport, clock, attempts=3)

    with pytest.raises(PlexUnavailableError) as raised:
        client.status()

    assert len(transport.requests) == 3
    assert raised.value.attempts == 3
    assert raised.value.cause == "timeout"
    assert str(raised.value) == (
        "Plex server is unavailable (no response within 10 s). Gave up after 3 attempt(s) over 6 s."
    )


def test_after_the_window_closes_every_unanswered_read_fails_at_once() -> None:
    clock = _Clock()
    transport = _Transport(failures=100)
    client = _client(transport, clock, attempts=10, window_seconds=10.0)

    with pytest.raises(PlexUnavailableError, match="retry window had closed"):
        client.status()
    first = len(transport.requests)
    with pytest.raises(PlexUnavailableError):
        client.status()

    # 2 + 4 s fit the 10 s window, 8 s more would not: three requests, then one per read.
    assert first == 3
    assert len(transport.requests) == first + 1
    assert clock.sleeps == [2.0, 4.0]
    retry = client.read_retry
    assert retry is not None and retry.document()["window_closed"] is True


def test_one_attempt_sends_each_read_once_with_the_plain_message() -> None:
    clock = _Clock()
    transport = _Transport(failures=1)
    client = _client(transport, clock, attempts=1)

    with pytest.raises(PlexUnavailableError) as raised:
        client.status()

    assert str(raised.value) == "Plex server is unavailable (no response within 10 s)."
    assert clock.sleeps == []


def test_a_refused_read_and_every_command_are_sent_once() -> None:
    clock = _Clock()
    refused = _Transport(
        failures=5, error=PlexIntegrationError("Plex rejected the request with HTTP 500.")
    )
    client = _client(refused, clock)
    with pytest.raises(PlexIntegrationError, match="HTTP 500"):
        client.status()
    assert len(refused.requests) == 1

    busy = _Transport(failures=5)
    client = _client(busy, clock)
    with pytest.raises(PlexUnavailableError):
        client.scan_directory("1", f"{ROOT}/Artist")
    with pytest.raises(PlexUnavailableError):
        client.refresh_item("123")
    assert [method for method, _url in busy.requests] == ["GET", "PUT"]
    assert clock.sleeps == []


def test_with_read_retry_copies_the_client_and_leaves_the_original_alone() -> None:
    clock = _Clock()
    transport = _Transport(failures=1)
    plain = PlexClient(SERVER, token="t", transport=transport)
    retrying = plain.with_read_retry(PlexReadRetry(sleep=clock.sleep, clock=clock))

    assert plain.read_retry is None
    assert retrying.status().machine_identifier == "m"
    assert len(transport.requests) == 2


# -- one query per album folder --------------------------------------------------------------


def _track(key: str, path: str) -> dict[str, object]:
    return {
        "ratingKey": key,
        "title": PurePosixPath(path).stem,
        "parentRatingKey": "90",
        "grandparentRatingKey": "80",
        "Media": [{"Part": [{"file": path}]}],
    }


class _Library:
    """A Plex stand-in whose ``file=`` filter is a case-insensitive substring match."""

    def __init__(self, paths: list[str]) -> None:
        self.tracks = [_track(str(index + 1), path) for index, path in enumerate(paths)]
        self.file_queries: list[str] = []

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], _timeout: float, _max: int
    ) -> bytes:
        assert method == "GET"
        query = parse_qs(urlparse(url).query)
        value = query["file"][0]
        self.file_queries.append(value)
        start = int(headers.get("X-Plex-Container-Start", "0"))
        size = int(headers.get("X-Plex-Container-Size", "2000"))
        matching = [
            track
            for track in self.tracks
            if value.casefold() in str(track["Media"][0]["Part"][0]["file"]).casefold()  # type: ignore[index]
        ]
        page = matching[start : start + size]
        return json.dumps({"MediaContainer": {"size": len(page), "Metadata": page}}).encode()


def test_files_sharing_a_folder_are_found_with_one_query_for_it() -> None:
    album = f"{ROOT}/Black Sabbath/Paranoid"
    other = f"{ROOT}/Black Sabbath/Paranoid (Deluxe)"
    single = f"{ROOT}/Hozier/Hozier - Jackie and Wilson.m4a"
    wanted = [f"{album}/0{n} - Song {n}.mp3" for n in range(1, 4)]
    library = _Library([*wanted, f"{album}/04 - Song 4.mp3", f"{other}/01 - Song 1.mp3", single])
    client = PlexClient(SERVER, token="t", transport=library)

    found = client.list_tracks_for_paths(
        "1", path_titles={path: None for path in [*wanted, single]}, allow_catalog_fallback=False
    )

    assert [track.matched_path for track in found] == [*wanted, single]
    assert {track.match_strategy for track in found} == {"exact_path"}
    # One query for the album folder (with its separator: not "Paranoid (Deluxe)"), one for
    # the lone file; not four.
    assert sorted(library.file_queries) == sorted([album + "/", single])


def test_a_file_the_folder_page_does_not_hold_keeps_its_own_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder = f"{ROOT}/Unfiled"
    wanted = [f"{folder}/A - {n}.mp3" for n in range(3)]
    library = _Library([*(f"{folder}/Z - {n}.mp3" for n in range(5)), *wanted])
    monkeypatch.setattr(plex, "_PAGE_SIZE", 2)
    client = PlexClient(SERVER, token="t", transport=library)

    found = client.list_tracks_for_paths(
        "1", path_titles={path: None for path in wanted}, allow_catalog_fallback=False
    )

    assert [track.matched_path for track in found] == wanted
    # The folder's first two pages (4 tracks) held none of them: each got its exact-path query.
    assert library.file_queries[:2] == [folder + "/"] * 2
    assert sorted(library.file_queries[2:]) == sorted(wanted)


def test_a_same_named_file_in_a_subfolder_is_not_taken_for_a_requested_one() -> None:
    album = f"{ROOT}/Artist/Album"
    wanted = [f"{album}/01 - Intro.mp3", f"{album}/02 - Song.mp3"]
    library = _Library([f"{album}/CD2/01 - Intro.mp3", wanted[1]])
    client = PlexClient(SERVER, token="t", transport=library)

    found = client.list_tracks_for_paths(
        "1", path_titles={path: None for path in wanted}, allow_catalog_fallback=False
    )

    assert [track.matched_path for track in found] == [wanted[1]]
    assert wanted[0] in library.file_queries


def test_a_lookup_that_fails_stops_the_queries_not_yet_sent() -> None:
    import threading
    import time

    lock = threading.Lock()
    sent: list[str] = []

    def failing(
        method: str, url: str, _headers: Mapping[str, str], _timeout: float, _max: int
    ) -> bytes:
        with lock:
            sent.append(url)
        time.sleep(0.05)
        raise PlexUnavailableError(
            "Plex server is unavailable (connection reset).", cause="connection_reset"
        )

    client = PlexClient(SERVER, token="t", transport=failing)
    # Twenty files in twenty folders: no folder query, twenty exact-path queries eight at a time.
    paths = {f"{ROOT}/Artist {n}/Song.mp3": None for n in range(20)}

    with pytest.raises(PlexUnavailableError):
        client.list_tracks_for_paths("1", path_titles=paths, allow_catalog_fallback=False)

    assert len(sent) <= 16
