"""0.7.54: safe multi-client access to the running BeatNeat instance.

Measured on a real library during a long write batch: ``library.play.status`` answered in 0.03 s,
``system.status`` timed out after 60 s and ``GET /health`` did not answer within 10 s (both copied
the 9.8 GB database and ran an integrity check), the bearer token existed only in an operator's
temporary file, and there was one full-access token. These tests cover the token files and their
user-only permission, the playback-only scope, liveness and readiness that never wait for a write,
the activity registry, and the playback bridge that reconnects across server restarts.
"""

from __future__ import annotations

import io
import json
import os
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi.testclient import TestClient

import beatneat.automation.access as access
from beatneat.automation.access import (
    ApiTokens,
    TokenPublicationError,
    file_is_user_only,
    publish_api_access,
    publish_secret_file,
    resolve_api_tokens,
)
from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.api import create_api_app
from beatneat.automation.playback_bridge import (
    BridgeError,
    PlaybackApiClient,
    handle_message,
    serve,
)
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings
from beatneat.db import sqlite_library

# TestClient and the real servers run on loopback sockets (no external network).
pytestmark = pytest.mark.allow_loopback

FULL = "full-access-token-0123456789"
PLAYBACK = "playback-token-0123456789"


class _Store:
    def __init__(self, values: dict[str, str] | None = None, *, broken: bool = False) -> None:
        self.values = dict(values or {})
        self.broken = broken

    def get(self, key: str) -> str | None:
        if self.broken:
            raise RuntimeError("no credential store")
        return self.values.get(key)

    def set(self, key: str, value: str) -> None:
        if self.broken:
            raise RuntimeError("no credential store")
        self.values[key] = value


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    opened = AutomationService.open(AppPaths.from_base(tmp_path))
    try:
        yield opened
    finally:
        opened.close()


def _tokens() -> ApiTokens:
    return ApiTokens(FULL, "argument", PLAYBACK, "credential_store")


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# --- tokens ---------------------------------------------------------------------------------------


def test_token_precedence_and_a_stable_generated_token() -> None:
    settings = UserSettings()
    store = _Store()

    generated = resolve_api_tokens(settings, environment={}, store=store)
    again = resolve_api_tokens(settings, environment={}, store=store)
    from_environment = resolve_api_tokens(
        settings, environment={"BEATNEAT_API_TOKEN": "environment-token"}, store=store
    )
    from_argument = resolve_api_tokens(
        settings,
        explicit="argument-token",
        environment={"BEATNEAT_API_TOKEN": "environment-token"},
        store=store,
    )

    assert generated.full_source == "generated" and generated.playback_source == "generated"
    assert again.full == generated.full and again.full_source == "credential_store"
    assert again.playback == generated.playback and generated.playback != generated.full
    assert len(generated.full) >= 40
    assert (from_environment.full, from_environment.full_source) == (
        "environment-token",
        "environment",
    )
    assert (from_argument.full, from_argument.full_source) == ("argument-token", "argument")
    # The playback token stays the stored one whichever full token wins.
    assert from_argument.playback == generated.playback
    without = resolve_api_tokens(
        UserSettings(automation_playback_token_enabled=False), environment={}, store=store
    )
    assert without.playback is None
    assert "playback_token" in without.describe() and FULL not in json.dumps(without.describe())


def test_an_unusable_credential_store_gives_an_ephemeral_token_and_says_so() -> None:
    tokens = resolve_api_tokens(UserSettings(), environment={}, store=_Store(broken=True))

    assert tokens.full_source == "ephemeral" and tokens.playback_source == "ephemeral"
    assert any("credential store" in warning for warning in tokens.warnings)
    assert all(tokens.full not in warning for warning in tokens.warnings)
    with pytest.raises(ValueError, match="eight"):
        resolve_api_tokens(UserSettings(), explicit="short", environment={}, store=_Store())


def test_scope_of_a_presented_token() -> None:
    tokens = _tokens()
    assert tokens.scope_of(FULL) == "full"
    assert tokens.scope_of(PLAYBACK) == "playback"
    assert tokens.scope_of("other-token-value") is None


# --- user-only token files ------------------------------------------------------------------------


def test_a_token_file_is_readable_by_the_user_only(tmp_path: Path) -> None:
    target = tmp_path / "tokens" / "automation-api-token.txt"

    publish_secret_file(target, "secret-value\n")
    publish_secret_file(target, "rotated-value\n")

    assert target.read_text(encoding="utf-8") == "rotated-value\n"
    assert file_is_user_only(target)
    if os.name == "nt":
        sddl = access._windows_dacl_sddl(target)
        # A protected DACL (no inherited entries) with one entry: the current user.
        assert sddl.startswith("D:P(A;;FA;;;S-1-") and sddl.count("(") == 1
    else:
        assert target.stat().st_mode & 0o777 == 0o600
    assert [path.name for path in target.parent.iterdir()] == [target.name]


def test_a_token_file_is_not_written_when_its_permission_cannot_be_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "automation-api-token.txt"
    monkeypatch.setattr(access, "file_is_user_only", lambda _path: False)

    with pytest.raises(TokenPublicationError, match="permission"):
        publish_secret_file(target, "secret-value\n")

    assert list(tmp_path.iterdir()) == []


def _published_in(folder: Path) -> UserSettings:
    return UserSettings(
        automation_token_file=str(folder / "api.txt"),
        automation_playback_token_file=str(folder / "playback.txt"),
    )


def test_the_new_address_waits_for_a_program_that_reads_the_old_one(tmp_path: Path) -> None:
    """Windows refuses to replace a file that somebody has open (0.9.11)."""

    settings = _published_in(tmp_path)
    first = publish_api_access(settings, _tokens(), host="127.0.0.1", port=8765)
    assert first.connection_file is not None
    reader = first.connection_file.open(encoding="utf-8")
    ends = threading.Timer(0.5, reader.close)
    ends.start()
    try:
        second = publish_api_access(settings, _tokens(), host="127.0.0.1", port=8766)
    finally:
        ends.join()

    assert second.refused == ()
    assert json.loads(first.connection_file.read_text(encoding="utf-8"))["port"] == 8766
    assert file_is_user_only(first.connection_file)
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.skipif(os.name != "nt", reason="only Windows refuses to replace an open file")
def test_a_file_that_stays_open_keeps_its_old_content_and_the_server_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    waited: list[float] = []
    monkeypatch.setattr(access.time, "sleep", waited.append)
    settings = _published_in(tmp_path)
    first = publish_api_access(settings, _tokens(), host="127.0.0.1", port=8765)
    assert first.token_file is not None and first.connection_file is not None
    before = first.connection_file.read_bytes()
    rotated = ApiTokens("rotated-full-token", "argument", "rotated-playback-token", "generated")

    with first.connection_file.open("rb"), first.token_file.open("rb"):
        second = publish_api_access(settings, rotated, host="127.0.0.1", port=8766)

    assert first.connection_file.read_bytes() == before
    assert first.token_file.read_text(encoding="utf-8").strip() == FULL
    assert file_is_user_only(first.connection_file) and file_is_user_only(first.token_file)
    assert not list(tmp_path.glob("*.tmp"))
    assert 0 < sum(waited) < 4.01  # at most two seconds for each of the two files
    said = "\n".join(second.refused)
    assert [reason.split(":")[0] for reason in second.refused] == [
        "API token file",
        "connection file",
    ]
    assert said.count("another program has it open") == 2
    assert all(reason in caplog.text for reason in second.refused)
    assert "rotated" not in caplog.text + said


def test_publication_writes_the_enabled_files_and_a_connection_file(tmp_path: Path) -> None:
    settings = UserSettings(
        automation_token_file=str(tmp_path / "a" / "api.txt"),
        automation_playback_token_file=str(tmp_path / "b" / "playback.txt"),
        automation_client_retry_seconds=30,
    )

    published = publish_api_access(settings, _tokens(), host="127.0.0.1", port=8765)

    assert published.refused == ()
    assert (tmp_path / "a" / "api.txt").read_text(encoding="utf-8").strip() == FULL
    assert (tmp_path / "b" / "playback.txt").read_text(encoding="utf-8").strip() == PLAYBACK
    connection = json.loads((tmp_path / "b" / "automation-api.json").read_text(encoding="utf-8"))
    assert connection["url"] == "http://127.0.0.1:8765"
    assert connection["client_retry_seconds"] == 30
    assert connection["playback_token_file"] == str(tmp_path / "b" / "playback.txt")
    assert FULL not in json.dumps(connection) and PLAYBACK not in json.dumps(connection)
    for path in (tmp_path / "a" / "api.txt", tmp_path / "b" / "automation-api.json"):
        assert file_is_user_only(path)

    off = UserSettings(
        automation_token_file_enabled=False,
        automation_playback_token_enabled=False,
        automation_token_file=str(tmp_path / "c" / "api.txt"),
    )
    nothing = publish_api_access(off, ApiTokens(FULL, "argument"), host="127.0.0.1", port=1)
    assert nothing.token_file is None and nothing.connection_file is None
    assert not (tmp_path / "c").exists()


def test_the_default_token_folder_is_the_unversioned_application_folder() -> None:
    from platformdirs import PlatformDirs

    expected = Path(PlatformDirs("MP3 Cleaner", "DanTheRealMan").user_data_dir)
    assert access.token_file_path.__defaults__ is None
    assert access.TOKEN_FILE_NAME == "automation-api-token.txt"
    assert expected.name == "MP3 Cleaner"
    # platformdirs names the author's folder on Windows only (~/.local/share/MP3 Cleaner on Linux).
    assert os.name != "nt" or expected.parent.name == "DanTheRealMan"


# --- scopes over HTTP -----------------------------------------------------------------------------


def test_the_playback_token_reaches_only_playback_status_and_readiness(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "playback_status", lambda: {"state": "idle"})
    monkeypatch.setattr(service, "stop_playback", lambda: {"state": "stopped"})
    monkeypatch.setattr(
        service, "plex_track_links", lambda **_kwargs: {"items": [], "unresolved": []}
    )
    app = create_api_app(service, tokens=_tokens())
    playback = _headers(PLAYBACK)

    with TestClient(app) as client:
        allowed = [
            client.get("/v1/library/play/status", headers=playback),
            client.post("/v1/library/play/stop", headers=playback),
            client.post("/v1/plex/track-links", json={"paths": []}, headers=playback),
            client.get("/v1/status/busy", headers=playback),
            client.get("/v1/system/status", headers=playback),
            client.get("/v1/system/activity", headers=playback),
            client.post(
                "/v1/operations/library.play.status", json={"arguments": {}}, headers=playback
            ),
            client.post("/v1/operations/system.status", json={"arguments": {}}, headers=playback),
        ]
        refused = [
            client.get("/v1/library/roots", headers=playback),
            client.get("/v1/capabilities", headers=playback),
            client.post(
                "/v1/operations/review.apply.execute", json={"arguments": {}}, headers=playback
            ),
            client.post(
                "/v1/operations/library.inventory.list", json={"arguments": {}}, headers=playback
            ),
            client.post("/v1/library/scan", json={"roots": []}, headers=playback),
        ]
        full = client.get("/v1/library/roots", headers=_headers(FULL))
        unknown = client.get("/v1/library/play/status", headers=_headers("wrong-token-1234"))
        missing = client.get("/v1/status/busy")

    assert [response.status_code for response in allowed] == [200] * len(allowed)
    assert [response.status_code for response in refused] == [403] * len(refused)
    assert refused[0].json()["detail"]["error"] == "token_scope_refused"
    assert refused[0].json()["detail"]["scope"] == "playback"
    assert full.status_code == 200
    assert unknown.status_code == 401 and missing.status_code == 401


def test_health_and_status_say_alive_and_ready_without_the_database_copy(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    import beatneat.application.diagnostics as diagnostics

    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("system.status must not copy the database")

    monkeypatch.setattr(diagnostics, "inspect_application_database", forbidden)
    monkeypatch.setattr(diagnostics.shutil, "copyfile", forbidden)
    app = create_api_app(service, tokens=_tokens())

    with TestClient(app) as client:
        health = client.get("/health").json()
        status = client.get("/v1/system/status", headers=_headers(FULL)).json()
        checked = client.get(
            "/v1/system/status", params={"integrity_check": "true"}, headers=_headers(FULL)
        ).json()

    assert health["status"] == "alive" and health["pid"] == os.getpid()
    assert "schema_revision" not in health
    assert status["status"] == "ready" and status["integrity"] == "not_checked"
    assert status["schema_revision"]
    assert checked["integrity"] == "ok" and checked["integrity_checked_at"]


# --- a long write ---------------------------------------------------------------------------------


class _Server:
    """A real uvicorn server on a free loopback port, in a thread."""

    def __init__(self, app: Any) -> None:
        self.server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", lifespan="off")
        )
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self) -> _Server:
        self.thread.start()
        deadline = time.monotonic() + 15
        while not self.server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("server did not start")
            time.sleep(0.02)
        return self

    @property
    def port(self) -> int:
        return int(self.server.servers[0].sockets[0].getsockname()[1])

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __exit__(self, *_exc: object) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=15)


def _get(url: str, token: str | None = None, timeout: float = 5.0) -> tuple[int, Any, float]:
    request = urllib.request.Request(url, headers={} if token is None else _headers(token))
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read()), time.monotonic() - started
    except urllib.error.HTTPError as exc:
        return exc.code, None, time.monotonic() - started


# 0.7.97 part B: a probe's budget under a busy host. The shared CI runner once
# measured system.status at 4.54 s (budget 3.0 s) while the host copied a 12.7 GB file; locally
# it answers in 16-31 ms. A real regression is a probe that waits behind the held write or the
# full worker pool: it blocks for as long as they are held (60 s here), so it misses the budget on
# every attempt. A slow host slows every probe alike. So each probe's budget grows with the same
# probe's latency on the idle server just before (``_LOAD_FACTOR`` times, never above
# ``_BUDGET_CEILING`` seconds, far below the 60 s a blocked probe waits), and the probe is asked
# up to ``_ATTEMPTS`` times while the load is still held: the best attempt must be within budget.
_LOAD_FACTOR = 20.0
_BUDGET_CEILING = 10.0
_ATTEMPTS = 3


def _budget(base: float, idle_seconds: float) -> float:
    """``base`` seconds, or ``_LOAD_FACTOR`` times the idle latency on a slow host (capped)."""

    return min(_BUDGET_CEILING, max(base, _LOAD_FACTOR * idle_seconds))


def _answers_at_once(
    url: str, token: str | None, *, budget: float
) -> tuple[int, Any, float, list[float]]:
    """The probe asked up to ``_ATTEMPTS`` times (stopping at the first answer within
    ``budget``): its status and document, the best latency and every latency measured. A
    timeout counts as a miss (the probe was blocked)."""

    latencies: list[float] = []
    best: tuple[int, Any, float] | None = None
    for _attempt in range(_ATTEMPTS):
        try:
            status, document, seconds = _get(url, token, timeout=_BUDGET_CEILING + 1.0)
        except (TimeoutError, urllib.error.URLError):
            latencies.append(float("inf"))
            continue
        latencies.append(seconds)
        if best is None or seconds < best[2]:
            best = (status, document, seconds)
        if status == 200 and seconds < budget:
            break
    if best is None:
        return 0, None, float("inf"), latencies
    return best[0], best[1], best[2], latencies


def test_a_probe_blocked_behind_the_load_misses_every_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The retry never hides a real regression: a probe that waits behind the held write fails
    every attempt, while one slowed by the host passes on a later attempt."""

    calls: list[float] = []

    def blocked(_url: str, _token: str | None = None, timeout: float = 5.0) -> Any:
        calls.append(timeout)
        raise TimeoutError("blocked behind the writer")

    monkeypatch.setattr(f"{__name__}._get", blocked)
    status, _document, best, latencies = _answers_at_once("http://x/", None, budget=3.0)
    assert status == 0 and best == float("inf") and len(latencies) == _ATTEMPTS

    answers = iter([(200, {}, 4.54), (200, {}, 0.03)])
    monkeypatch.setattr(f"{__name__}._get", lambda *_args, **_kwargs: next(answers))
    status, _document, best, latencies = _answers_at_once("http://x/", None, budget=3.0)
    assert status == 200 and best == 0.03 and latencies == [4.54, 0.03]
    # The budget follows a slow host's idle latency, but never past the ceiling.
    assert _budget(3.0, 0.016) == 3.0
    assert _budget(3.0, 0.4) == 8.0
    assert _budget(3.0, 5.0) == _BUDGET_CEILING


def _post(url: str, body: dict[str, Any], token: str, timeout: float = 60.0) -> int:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        method="POST",
        headers={**_headers(token), "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status)
    except urllib.error.HTTPError as exc:
        return int(exc.code)


def test_probes_answer_at_once_during_a_long_write_and_a_full_worker_pool(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The measurement as a test: a Full Auto that holds the database writer, plus
    more blocked requests than the server has worker threads; liveness, readiness, status and
    the player still answer in well under a second."""

    release = threading.Event()
    entered = threading.Event()

    def long_full_auto(*_args: object, **_kwargs: object) -> dict[str, Any]:
        entered.set()
        release.wait(60)
        return {"status": "completed"}

    def slow_read() -> dict[str, Any]:
        release.wait(60)
        return {"items": [], "count": 0}

    monkeypatch.setattr(service, "execute_full_auto", long_full_auto)
    monkeypatch.setattr(service, "list_roots", slow_read)
    monkeypatch.setattr(service, "playback_status", lambda: {"state": "playing"})
    writer = sqlite_library.connect(service.paths.database_path, timeout=1, isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")  # the batch holds the database writer
    threads: list[threading.Thread] = []
    try:
        with _Server(create_api_app(service, tokens=_tokens())) as server:
            # 0.7.97 part B: each probe's latency on the idle server sets its budget's scale.
            idle = {
                name: min(_get(server.url + route, token)[2] for _ in range(2))
                for name, route, token in (
                    ("health", "/health", None),
                    ("busy", "/v1/status/busy", PLAYBACK),
                    ("status", "/v1/system/status", PLAYBACK),
                )
            }
            write = threading.Thread(
                target=_post,
                args=(
                    server.url + "/v1/operations/library.full_auto.execute",
                    {"arguments": {"paths": ["C:/x.mp3"], "confirmation_id": "c"}},
                    FULL,
                ),
            )
            write.start()
            threads.append(write)
            assert entered.wait(10)
            for _ in range(45):  # more than the 40 worker threads
                reader = threading.Thread(
                    target=_get, args=(server.url + "/v1/library/roots", FULL, 60.0)
                )
                reader.start()
                threads.append(reader)
            time.sleep(0.5)

            budgets = {
                "health": _budget(1.0, idle["health"]),
                "busy": _budget(1.0, idle["busy"]),
                "status": _budget(3.0, idle["status"]),
            }
            health = _answers_at_once(server.url + "/health", None, budget=budgets["health"])
            busy = _answers_at_once(
                server.url + "/v1/status/busy", PLAYBACK, budget=budgets["busy"]
            )
            status = _answers_at_once(
                server.url + "/v1/system/status", PLAYBACK, budget=budgets["status"]
            )
            measured = {"idle": idle, "budgets": budgets}

            assert health[0] == 200 and health[2] < budgets["health"], (health[3], measured)
            assert busy[0] == 200 and busy[2] < budgets["busy"], (busy[3], measured)
            assert status[0] == 200 and status[2] < budgets["status"], (status[3], measured)
            # The load was still held while the probes answered (a probe passed by waiting for
            # it to end would have taken the 60 s the held write lasts).
            assert not release.is_set()
            document = busy[1]
            assert document["busy"] is True and document["writing"] is True
            operations = [item["operation"] for item in document["operations"]]
            assert operations[0] == "library.full_auto.execute"
            assert document["operations"][0]["effect"] == "writes media and database"
            assert document["worker_threads"]["busy"] == document["worker_threads"]["capacity"]
            assert status[1]["status"] == "ready"
            release.set()
            for thread in threads:
                thread.join(30)
            # The worker pool drained: the player answers again within a second.
            play = _answers_at_once(
                server.url + "/v1/library/play/status",
                PLAYBACK,
                budget=_budget(1.0, idle["busy"]),
            )
            assert play[0] == 200 and play[2] < _budget(1.0, idle["busy"]), play[3]
            after = _get(server.url + "/v1/status/busy", PLAYBACK)[1]
            assert after["busy"] is False and after["last_finished"] is not None
    finally:
        release.set()
        writer.execute("ROLLBACK")
        writer.close()
        for thread in threads:
            thread.join(5)


def test_the_activity_registry_tracks_and_forgets(service: AutomationService) -> None:
    registry = ActivityRegistry(effects={"review.apply.execute": "writes media"})
    with registry.track("review.apply.execute", transport="http"):
        snapshot = registry.snapshot()
    after = registry.snapshot()

    assert snapshot["busy"] and snapshot["writes_in_flight"] == 1
    assert snapshot["operations"][0]["writes"] is True
    assert after["busy"] is False and after["completed_since_start"] == 1
    assert after["last_finished"]["outcome"] == "completed"
    with pytest.raises(RuntimeError), registry.track("x", transport="cli"):
        raise RuntimeError("boom")
    assert registry.snapshot()["last_finished"]["outcome"] == "failed"
    activity = service.invoke("system.activity", {})
    assert activity["busy"] is False and activity["writer_lease"]["present"] is False
    assert activity["ready"]["playback"] is True


def test_mcp_tool_calls_are_registered(service: AutomationService) -> None:
    import anyio

    from beatneat.automation.mcp_server import create_mcp_server

    server = create_mcp_server(service)
    seen: list[dict[str, Any]] = []

    def roots() -> dict[str, Any]:
        seen.append(service.activity.snapshot())
        return {"items": [], "count": 0}

    service.list_roots = roots  # type: ignore[method-assign]

    async def run() -> None:
        await server.call_tool("library_list_roots", {})
        await server.call_tool("system_activity", {})

    anyio.run(run)

    assert seen[0]["operations"][0]["operation"] == "library.roots.list"
    assert seen[0]["operations"][0]["transport"] == "mcp"
    assert service.activity.snapshot()["busy"] is False


# --- the playback bridge --------------------------------------------------------------------------


class _Response(io.BytesIO):
    status = 200

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


def _connection(tmp_path: Path, url: str, retry: float = 5.0) -> tuple[Path, Path]:
    token_file = tmp_path / "automation-api-playback-token.txt"
    token_file.write_text(PLAYBACK + "\n", encoding="utf-8")
    connection = tmp_path / "automation-api.json"
    connection.write_text(
        json.dumps(
            {"url": url, "playback_token_file": str(token_file), "client_retry_seconds": retry}
        ),
        encoding="utf-8",
    )
    return connection, token_file


def test_the_bridge_retries_while_the_server_restarts(tmp_path: Path) -> None:
    connection, _token_file = _connection(tmp_path, "http://127.0.0.1:1")
    calls: list[str] = []

    def opener(request: urllib.request.Request, timeout: float) -> _Response:
        calls.append(request.full_url)
        if len(calls) < 3:
            raise urllib.error.URLError(ConnectionRefusedError("refused"))
        assert request.get_header("Authorization") == f"Bearer {PLAYBACK}"
        return _Response(b'{"state": "idle"}')

    sleeps: list[float] = []
    client = PlaybackApiClient(connection_file=connection, opener=opener, sleep=sleeps.append)

    assert client.call("GET", "/v1/library/play/status") == {"state": "idle"}
    assert len(calls) == 3 and sleeps == [0.5, 1.0]


def test_the_bridge_gives_up_after_the_retry_window(tmp_path: Path) -> None:
    connection, _token_file = _connection(tmp_path, "http://127.0.0.1:1", retry=2.0)
    now = [0.0]

    def opener(_request: urllib.request.Request, timeout: float) -> _Response:
        raise urllib.error.URLError(ConnectionRefusedError("refused"))

    def sleep(seconds: float) -> None:
        now[0] += seconds

    client = PlaybackApiClient(
        connection_file=connection, opener=opener, sleep=sleep, clock=lambda: now[0]
    )

    with pytest.raises(BridgeError, match=r"retried for 2 s"):
        client.call("GET", "/v1/library/play/status")


def test_the_bridge_reads_the_token_again_on_401(tmp_path: Path) -> None:
    connection, token_file = _connection(tmp_path, "http://127.0.0.1:1")
    seen: list[str | None] = []

    def opener(request: urllib.request.Request, timeout: float) -> _Response:
        header = request.get_header("Authorization")
        seen.append(header)
        if header == f"Bearer {PLAYBACK}":
            token_file.write_text("rotated-playback-token\n", encoding="utf-8")
            raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, None)
        return _Response(b'{"state": "idle"}')

    client = PlaybackApiClient(connection_file=connection, opener=opener, sleep=lambda _s: None)

    assert client.call("GET", "/v1/library/play/status") == {"state": "idle"}
    assert seen == [f"Bearer {PLAYBACK}", "Bearer rotated-playback-token"]


def test_the_bridge_speaks_mcp_over_stdio(tmp_path: Path) -> None:
    connection, _token_file = _connection(tmp_path, "http://127.0.0.1:1")
    requests: list[tuple[str, str, Any]] = []

    def opener(request: urllib.request.Request, timeout: float) -> _Response:
        body = None if request.data is None else json.loads(request.data)
        requests.append((request.get_method(), request.full_url, body))
        if request.full_url.endswith("/v1/library/play"):
            raise urllib.error.HTTPError(
                request.full_url,
                400,
                "Bad Request",
                {},
                io.BytesIO(b'{"detail": "outside the library"}'),
            )
        return _Response(b'{"state": "idle"}')

    client = PlaybackApiClient(connection_file=connection, opener=opener, sleep=lambda _s: None)
    lines = [
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-06-18"},
            }
        ),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "library_play_status", "arguments": {}},
            }
        ),
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "library_play",
                    "arguments": {"path": "C:/x.mp3", "preview_seconds": 30},
                },
            }
        ),
        json.dumps({"jsonrpc": "2.0", "id": 5, "method": "server/discover"}),
    ]
    output = io.StringIO()

    serve(client, lines, output)

    responses = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [response["id"] for response in responses] == [1, 2, 3, 4, 5]
    assert responses[0]["result"]["protocolVersion"] == "2025-06-18"
    names = {tool["name"] for tool in responses[1]["result"]["tools"]}
    assert {"library_play", "library_play_status", "plex_track_links"} <= names
    assert responses[2]["result"]["structuredContent"] == {"state": "idle"}
    assert responses[3]["result"]["isError"] is True
    assert "outside the library" in responses[3]["result"]["content"][0]["text"]
    assert responses[4]["error"]["code"] == -32601
    assert requests[1] == (
        "POST",
        "http://127.0.0.1:1/v1/library/play",
        {"path": "C:/x.mp3", "preview_seconds": 30},
    )
    assert handle_message(client, {"jsonrpc": "2.0", "method": "x"}) is None


def test_the_bridge_reconnects_to_a_restarted_server(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(service, "playback_status", lambda: {"state": "idle"})
    settings = UserSettings(
        automation_token_file=str(tmp_path / "api.txt"),
        automation_playback_token_file=str(tmp_path / "playback.txt"),
    )
    with _Server(create_api_app(service, tokens=_tokens())) as first:
        publish_api_access(settings, _tokens(), host="127.0.0.1", port=first.port)
        client = PlaybackApiClient(
            connection_file=tmp_path / "automation-api.json", retry_seconds=30
        )
        assert client.call("GET", "/v1/library/play/status") == {"state": "idle"}
    result: dict[str, Any] = {}

    def call() -> None:
        try:
            result["value"] = client.call("GET", "/v1/library/play/status")
        except BridgeError as exc:  # pragma: no cover - reported by the assertion below
            result["error"] = str(exc)

    waiting = threading.Thread(target=call)
    waiting.start()
    time.sleep(1.0)
    assert waiting.is_alive()  # the server is down: the call waits instead of failing
    rotated = ApiTokens(FULL, "argument", "rotated-playback-token", "generated")
    with _Server(create_api_app(service, tokens=rotated)) as second:
        publish_api_access(settings, rotated, host="127.0.0.1", port=second.port)
        waiting.join(30)
    assert result == {"value": {"state": "idle"}}


# --- the CLI --------------------------------------------------------------------------------------


def test_the_api_command_publishes_tokens_and_never_prints_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    paths = AppPaths.from_base(tmp_path / "app")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    ran: dict[str, Any] = {}

    def fake_run(server: Any) -> None:
        # 0.7.69: the API command runs a uvicorn.Server (system.drain stops it gracefully).
        app = server.config.app
        ran.update(port=server.config.port, host=server.config.host)
        with TestClient(app) as client:
            ran["health"] = client.get("/health").status_code
            ran["busy"] = client.get(
                "/v1/status/busy", headers=_headers(_published("automation-api-playback-token.txt"))
            ).status_code

    monkeypatch.setattr(uvicorn.Server, "run", fake_run)

    assert main(["automation", "api", "--port", "8799"]) == 0

    captured = capsys.readouterr()
    full = _published("automation-api-token.txt")
    playback = _published("automation-api-playback-token.txt")
    assert ran["port"] == 8799 and ran["health"] == 200 and ran["busy"] == 200
    assert full not in captured.out + captured.err
    assert playback not in captured.out + captured.err
    assert "API token from generated" in captured.err
    assert "user-only" in captured.err
    connection = json.loads(
        (access.default_token_directory() / "automation-api.json").read_text(encoding="utf-8")
    )
    assert connection["port"] == 8799
    # A second start reuses the stored tokens (clients survive restarts).
    assert main(["automation", "api", "--port", "8799"]) == 0
    assert _published("automation-api-token.txt") == full
    assert "API token from credential_store" in capsys.readouterr().err


def _published(name: str) -> str:
    return (access.default_token_directory() / name).read_text(encoding="utf-8").strip()


def test_the_client_mode_and_the_bridge_installer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = [json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})]
    monkeypatch.setattr("sys.stdin", io.StringIO("\n".join(lines) + "\n"))

    assert main(["automation", "mcp", "--client", "--retry-seconds", "0"]) == 0
    listed = json.loads(capsys.readouterr().out.splitlines()[0])
    assert any(tool["name"] == "library_play" for tool in listed["result"]["tools"])
    assert main(["automation", "mcp", "--client", "--playback-only"]) == 2

    target = tmp_path / "bridge"
    assert main(["automation", "playback-bridge", "--install", str(target)]) == 0
    installed = target / "beatneat_playback_bridge.py"
    source = installed.read_text(encoding="utf-8")
    assert "import beatneat" not in source and "from beatneat" not in source
    assert "claude mcp add --scope user beatneat-playback" in capsys.readouterr().out


def test_the_status_command_runs_the_integrity_check_on_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))

    assert main(["automation", "status", "--json"]) == 0
    quick = json.loads(capsys.readouterr().out)
    assert main(["automation", "status", "--json", "--integrity"]) == 0
    checked = json.loads(capsys.readouterr().out)

    assert quick["status"] == "ready" and quick["integrity"] == "not_checked"
    assert checked["integrity"] == "ok"


def test_the_full_integrity_option_checks_the_live_database_through_a_reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from beatneat.application import diagnostics

    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    assert main(["automation", "status", "--json"]) == 0
    capsys.readouterr()
    statements: list[str] = []
    connect = diagnostics.sqlite_library.connect

    def traced(*args: Any, **kwargs: Any) -> Any:
        connection = connect(*args, **kwargs)
        if args and "mode=ro" in str(args[0]):
            connection.set_trace_callback(statements.append)
        return connection

    monkeypatch.setattr(diagnostics.sqlite_library, "connect", traced)
    assert main(["automation", "status", "--json", "--full-integrity"]) == 0
    assert json.loads(capsys.readouterr().out)["integrity"] == "ok"
    assert "PRAGMA query_only = ON" in statements
    assert "PRAGMA integrity_check" in statements
    assert "PRAGMA quick_check" not in statements
