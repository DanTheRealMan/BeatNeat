"""Cross-process scenarios for a desktop that delegates writes to the automation server."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, replace
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QFileDialog, QLabel, QListWidget, QMessageBox
from pytestqt.exceptions import TimeoutError as QtTimeout
from sqlalchemy import event, select
from tests.ui.owner_route_fakes import install_recording_check
from tests.ui.test_v0863_recovery_recheck_ui import _reservations
from tests.ui.test_v0865_review_saved_covers import _choose_cover, _embedded, _row_of, _select
from tests.unit.automation.test_rv1_probe_server_dates import _FILE_DATE, _seed
from tests.unit.automation.test_v0861_repair_on_apply import _second_track
from tests.unit.automation.test_v092_review_recording import _PRINT

from beatneat.application import uat_seed
from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationExecutor
from beatneat.application.database_maintenance import DatabaseMaintenanceService
from beatneat.application.diagnostics import inspect_application_database
from beatneat.application.maintenance_activity import MAINTENANCE_SCOPE
from beatneat.application.release_policy import ORIGINAL_ALBUM_VERIFICATION_MARKER
from beatneat.application.uat_seed import UatSeedResult
from beatneat.automation.browser_review.app import COOKIE_NAME, PROOF_HEADER
from beatneat.automation.desktop_server import (
    API_SERVER_KIND,
    DESKTOP_WRITER_HEADER,
    DesktopServer,
)
from beatneat.automation.desktop_versions import DESKTOP_VERSION_HEADER
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.db.writer_lease import WriterLease
from beatneat.installer.environment import (
    install_sandbox_hooks,
    sandbox_environment,
    sandbox_locations,
)
from beatneat.loopback_http import ServerHTTPConnection, UnverifiedPeer
from beatneat.ui import review_apply_controller, server_review_apply, table_widgets
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND, DesktopWriter
from beatneat.ui.list_layout_store import LocalLayoutStore
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.write_confirmation import WriteConfirmationSpec

pytestmark = [pytest.mark.allow_loopback, pytest.mark.timeout(240)]


class ReviewRouteGap(RuntimeError):
    pass


_READ_ONLY = "This window is read-only while the background server writes."
REPOSITORY = Path(__file__).resolve().parents[2]

# Only platform paths and external I/O are redirected. The child runs the normal CLI with its
# own writer lease, authenticates requests, and starts the shipped browser Review listener.
_SERVER = """
import functools
import os
import socket
import sys
import threading
from pathlib import Path

from beatneat.automation.browser_review import listener
from beatneat.cli import main
from beatneat.config import AppPaths

root = Path(sys.argv[1])
assert root.is_absolute() and (root / "hooks" / "sitecustomize.py").is_file()
AppPaths.from_platform = classmethod(lambda cls: cls.from_base(root))

# Bind in the child. Both actual listeners stay open through handoff to Uvicorn. The
# parent cannot probe a port another worker (or its own TCP client) took in between.
api = listener.bind_review_listener(0, ipv6=False).sockets[0]
browser = listener.bind_review_listener(0)
api_port = api.getsockname()[1]
browser_port = browser.addresses[0].port
assert api_port != browser_port and not {api_port, browser_port} & {8765, 32400}
route_addresses = {("127.0.0.1", api_port), ("127.0.0.1", browser_port)}
listener.bind_review_listener = lambda port: browser
run_with_review = listener.run_with_review

def serve(api_server, review, bound):
    assert bound is browser
    api_server.serve = functools.partial(api_server.serve, sockets=[api])
    target = Path(sys.argv[2])
    pending = target.with_suffix(".tmp")
    pending.write_text(f"{os.getpid()} {api_port} {browser_port}", encoding="ascii")
    pending.replace(target)
    run_with_review(api_server, review, bound)

listener.run_with_review = serve
socketpair_state = threading.local()
new_socketpair = socket.socketpair

def self_pipe(*args, **kwargs):
    # Windows implements the asyncio wakeup pipe with a new local listener.
    socketpair_state.creating = True
    try:
        return new_socketpair(*args, **kwargs)
    finally:
        socketpair_state.creating = False

def isolated_connect(connect):
    def connect_to_test_address(sock, address):
        if address in route_addresses:
            return connect(sock, address)
        if (
            getattr(socketpair_state, "creating", False)
            and isinstance(address, tuple)
            and address[0] in {"127.0.0.1", "::1"}
            and address[1] not in {8765, 32400}
        ):
            return connect(sock, address)
        raise OSError("The scenario may connect only to its synthetic local services.")
    return connect_to_test_address

socket.socketpair = self_pipe
socket.socket.connect = isolated_connect(socket.socket.connect)
socket.socket.connect_ex = isolated_connect(socket.socket.connect_ex)
sys.path[:0] = sys.argv[3:5]
if (root / "test-fpcalc").is_file():
    import pytest
    from owner_route_fakes import install_recording_check
    install_recording_check(root, pytest.MonkeyPatch())
if (root / "offline-research").is_file():
    from beatneat.application.identification_service import IdentificationOutcome
    from types import SimpleNamespace
    from scripts.ui_sweep import install_offline_doubles
    install_offline_doubles(SimpleNamespace(database=AppPaths.from_base(root).database_path))
    from beatneat.automation import service as automation_service

    class CompletedOfflineResearch:
        def identify(self, source, **_options):
            assert source.parent == root / "media"
            return IdentificationOutcome(
                "review_required", 1, "synthetic-result", "Uses the fixture's catalog evidence."
            )

    automation_service.create_deep_research_service = (
        lambda *_args, **_kwargs: CompletedOfflineResearch()
    )
plex = root / "fake-plex.json"
if plex.is_file():
    from owner_route_fakes import install
    install(root, plex)
raise SystemExit(main(["automation", "api", "--host", "127.0.0.1", "--port", str(api_port)]))
"""


@dataclass(frozen=True, slots=True)
class Reply:
    status: int
    text: str
    cookie_header: str | None

    def document(self) -> dict[str, Any]:
        assert 200 <= self.status < 300, (
            f"Synthetic endpoint returned HTTP {self.status}: {self.text}"
        )
        return json.loads(self.text)


@dataclass(slots=True)
class Loopback:
    port: int
    headers: dict[str, str]

    def request(
        self, method: str, path: str, payload: dict[str, Any] | None = None, *, timeout: float = 15
    ) -> Reply:
        assert self.port not in {0, 8765, 32400}
        connection = ServerHTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            connection.request(
                method,
                path,
                None if payload is None else json.dumps(payload),
                headers={"Content-Type": "application/json", **self.headers},
            )
            with connection.getresponse() as response:
                return Reply(
                    response.status,
                    response.read().decode("utf-8"),
                    response.getheader("Set-Cookie"),
                )
        finally:
            connection.close()


@dataclass(slots=True)
class OwnerSetup:
    qtbot: Any
    seeded: UatSeedResult
    sessions: SessionFactory
    client: Loopback
    browser_port: int
    access: str
    desktop_writes: list[str]
    second: tuple[Path, str] | None

    def operation(
        self, operation: str, *, timeout: float = 15, **arguments: object
    ) -> dict[str, Any]:
        return self.client.request(
            "POST", f"/v1/operations/{operation}", {"arguments": arguments}, timeout=timeout
        ).document()

    def approval(self) -> Any:
        with self.sessions() as session:
            return IdentificationReviewRepository(session).get_approved_decision(
                self.seeded.source_path, self.seeded.candidate_id
            )

    @contextmanager
    def desktop(self, *, local: bool = False, durable_sql: bool = False) -> Iterator[MainWindow]:
        engine = create_database(self.seeded.app_paths.database_path)
        if durable_sql:
            # The test process normally disables SQLite fsync. The server subprocess configures
            # its real default, so a latency comparison must put that default back here.
            @event.listens_for(engine, "connect")
            def use_real_sync(connection: Any, _record: object) -> None:
                connection.execute("PRAGMA synchronous=FULL").close()

            engine.dispose()
        sessions = create_session_factory(engine)
        recovered: list[bool] = []

        def recover() -> int:
            recovered.append(True)
            return 0

        writer = DesktopWriter(WriterLease(engine, kind=DESKTOP_WRITER_KIND), recover=recover)
        assert writer.start() is local
        assert recovered == ([True] if local else [])

        if not local:

            @event.listens_for(engine, "before_cursor_execute")
            def watch_writes(_conn, _cursor, statement, _params, _context, _many):
                verb = statement.lstrip().partition(" ")[0].upper()
                if verb in {"INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER"}:
                    self.desktop_writes.append(verb)

        paths = self.seeded.app_paths
        window = MainWindow(sessions, cache_dir=paths.cache_dir)
        self.qtbot.addWidget(window)
        try:
            window.attach_database_writer(writer)
            window.resize(1300, 800)
            window.show()
            if not local:
                assert window.database_writer_state == "read_only"
                holder = window.writer_lease_controller.tool_server_holder()
                assert holder is not None and holder.kind == API_SERVER_KIND
                self.qtbot.waitUntil(
                    window.writer_lease_controller.tool_server_connected, timeout=15_000
                )
            window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
            window.review_queue_controller.set_review_state_filter("all")
            yield window
        finally:
            window.close()
            if not local:
                event.remove(engine, "before_cursor_execute", watch_writes)
            writer.stop()
            engine.dispose()

    def select(self, window: MainWindow) -> None:
        self.qtbot.waitUntil(
            lambda: window.review_page.review_model.rowCount() >= 1, timeout=10_000
        )
        _select(window, (_row_of(window, self.seeded.source_path),))
        self.qtbot.waitUntil(
            lambda: window.review_selection.candidate_id == self.seeded.candidate_id,
            timeout=10_000,
        )

    def browser(self, launch: dict[str, Any] | None = None) -> Loopback:
        if launch is None:
            launch = self.client.request(
                "POST", "/v1/review-browser/launch", {"family": "ipv4"}
            ).document()
        origin = f"http://127.0.0.1:{self.browser_port}"
        assert launch["origin"] == origin
        code = launch["url"].partition("#launch=")[2]
        browser = Loopback(self.browser_port, {"Origin": origin, "Sec-Fetch-Site": "same-origin"})
        page = browser.request("GET", "/review")
        assert page.status == 200
        nonce = re.search(r'name="mp3c-bootstrap" content="([^"]+)"', page.text)
        assert nonce is not None
        exchange = browser.request(
            "POST", "/review/session/exchange", {"code": code, "nonce": nonce[1]}
        )
        proof = exchange.document()["proof"]
        cookie = SimpleCookie(exchange.cookie_header)
        # Present the exact session cookie minted for this loopback origin.
        browser.headers.update(
            {"Cookie": f"{COOKIE_NAME}={cookie[COOKIE_NAME].value}", PROOF_HEADER: proof}
        )
        return browser


@pytest.fixture
def library(
    tmp_path: Path, qtbot: Any, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Iterator[OwnerSetup]:
    owner: OwnerSetup | None = None
    original_connect = socket.socket.connect

    def loopback_only(sock: socket.socket, address: tuple[str, int]) -> None:
        if (
            owner is None
            or not owner.client.port
            or address
            not in {
                ("127.0.0.1", owner.client.port),
                ("127.0.0.1", owner.browser_port),
            }
        ):
            raise OSError("The scenario blocked a connection outside its two listeners.")
        original_connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", loopback_only)
    values = dict(getattr(request, "param", {}))
    spelling_only = bool(values.pop("spelling_only", False))
    add_second = bool(values.pop("second", False))
    fake_plex = bool(values.pop("plex", False))
    refuse_second = bool(values.pop("refuse_second", False))
    online = bool(values.pop("online", False))
    if values.pop("timing_audio", False):

        def write_timing_audio(path: Path) -> None:
            # MPEG-1 Layer III, 128 kbps and 44.1 kHz. Synthetic, with whole frame extents.
            frame = b"\xff\xfb\x90\x64" + bytes(413)
            uat_seed._write_synthetic_id3(path, frame * 16_000)

        monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", write_timing_audio)
    if online:
        encoder = shutil.which("ffmpeg")
        if not encoder:
            pytest.skip("FFmpeg is needed to make the decodable synthetic Full Auto source.")

        def write_decodable_tone(path: Path) -> None:
            frames = path.with_name("invented-tone.mp3")
            result = subprocess.run(
                [
                    encoder,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-nostdin",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=660:sample_rate=44100",
                    "-t",
                    "3",
                    "-c:a",
                    "libmp3lame",
                    "-id3v2_version",
                    "0",
                    str(frames),
                ],
                capture_output=True,
                timeout=25,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            assert result.returncode == 0, result.stderr.decode(errors="replace")
            uat_seed._write_synthetic_id3(path, frames.read_bytes())
            frames.unlink()
            tags = ID3(path)
            tags.delall("APIC")
            tags.save(path)

        monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", write_decodable_tone)
    if online:
        values.update(
            title="Synthetic Source",
            album="Synthetic Source Album",
            composer="Mira North",
            confidence_score=0.99,
            recording_confidence_score=0.99,
            release_confidence_score=0.99,
        )
    seed, service = _seed(tmp_path, "owner-routes", **values)
    second = (
        _second_track(service, seed, "Second Harbour.mp3", "Second reviewed title")
        if add_second
        else None
    )
    if spelling_only:
        with service.session_factory.begin() as session:
            current = session.scalar(select(InventoryRecordModel))
            proposed = session.get(IdentificationCandidateModel, seed.candidate_id)
            assert current is not None and proposed is not None and current.title
            proposed.title = current.title.upper()
            for field in (
                "artist",
                "album",
                "album_artist",
                "genre",
                "composer",
                "producer",
                "publisher",
            ):
                setattr(proposed, field, getattr(current, field))
            for field in ("track_number", "track_total", "disc_number", "disc_total"):
                setattr(proposed, f"release_{field}", getattr(current, field))
    root = seed.root
    if online:
        (root / "offline-research").touch()
    if fake_plex:
        paths = [str(seed.source_path), *([str(second[0])] if second is not None else [])]
        (root / "fake-plex.json").write_text(
            json.dumps({"paths": paths, "refuse_second": refuse_second}), encoding="utf-8"
        )
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_sync_mode": "automatic",
                "plex_library_key": "1",
                "plex_server_url": "http://127.0.0.1:1",
                "plex_windows_root": str(seed.media_directory),
                "plex_server_root": "/music",
                "path_update_mode": "standardized" if refuse_second else "keep_current",
                "naming_template": "{title}.mp3",
            }
        )
    port_access = secrets.token_urlsafe(32)
    service.update_settings(
        {
            "automation_token_file": str(root / "desktop-access"),
            "automation_playback_token_enabled": False,
            "browser_review_mode": "decisions",
            "browser_review_apply_enabled": True,
            "browser_review_apply_verification": "desktop",
            "online_lookup_enabled": online,
            "embed_artwork": True,
            "update_check_schedule": "on_request",
            "full_auto_processing_enabled": True,
        }
    )
    service.close()
    engine = create_database(seed.app_paths.database_path)
    sessions = create_session_factory(engine)

    try:
        owner = OwnerSetup(
            qtbot,
            seed,
            sessions,
            Loopback(0, {"Authorization": f"Bearer {port_access}"}),
            0,
            port_access,
            [],
            second,
        )
        yield owner
    finally:
        engine.dispose()


@contextmanager
def automation_server(library: OwnerSetup) -> Iterator[OwnerSetup]:
    root = library.seeded.root
    api = library.client
    locations = sandbox_locations(root)
    locations.temp.mkdir(parents=True, exist_ok=True)
    install_sandbox_hooks(root)
    environment = sandbox_environment(
        root,
        locations,
        {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("MP3_CLEANER_", "BEATNEAT_"))
        },
    )
    environment["BEATNEAT_API_TOKEN"] = library.access
    environment["PYTHONUNBUFFERED"] = "1"
    output_path = root / "server.log"
    listeners = root / f"listeners-{secrets.token_hex(8)}"
    with (
        output_path.open("wb") as capture,
        subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-c",
                _SERVER,
                str(root),
                str(listeners),
                str(Path(__file__).parent),
                str(REPOSITORY),
            ],
            env=environment,
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=capture,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as process,
    ):
        worker_pid = None

        def writer_ready() -> bool:
            nonlocal worker_pid
            assert process.poll() is None, output_path.read_text(encoding="utf-8", errors="replace")
            if worker_pid is None:
                try:
                    announcement = listeners.read_text(encoding="ascii")
                except (FileNotFoundError, PermissionError):
                    # Windows can expose the new name before the rename handle is closed.
                    # The same 60-second startup deadline bounds this wait.
                    return False
                worker_pid, first, second = map(int, announcement.split())
                assert first != second and not {first, second} & {0, 8765, 32400}
                api.port, library.browser_port = first, second
            try:
                health = api.request("GET", "/v1/status/busy", timeout=0.5)
            except (ConnectionError, TimeoutError, UnverifiedPeer):
                return False
            status = health.document()
            assert status["process"]["pid"] == worker_pid
            return status["ready"]["writes"] is True

        ready = False
        try:
            try:
                library.qtbot.waitUntil(writer_ready, timeout=60_000)
            except QtTimeout:
                pytest.fail(output_path.read_text(encoding="utf-8", errors="replace"))
            ready = True
            yield library
        finally:
            try:
                if process.poll() is None and ready:
                    api.request(
                        "POST", "/v1/system/drain", {"exit_when_drained": True, "stop_runs": True}
                    ).document()
                    process.wait(timeout=40)
                if ready:
                    assert process.returncode == 0
                    assert library.desktop_writes == []
            finally:
                api.port = library.browser_port = 0
                if process.poll() is None:
                    if os.name == "nt":
                        subprocess.run(
                            ["taskkill", "/pid", str(process.pid), "/t", "/f"],
                            capture_output=True,
                            timeout=5,
                            check=False,
                        )
                    else:
                        process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)


@pytest.fixture
def setup(library: OwnerSetup) -> Iterator[OwnerSetup]:
    with automation_server(library) as active:
        yield active


def test_the_server_owns_both_ports_before_the_first_probe(
    library: OwnerSetup, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = True
    connect = socket.socket.connect
    read_text = Path.read_text
    contested = False

    def opening(path: Path, *args: Any, **kwargs: Any) -> str:
        nonlocal contested
        if path.name.startswith("listeners-") and path.is_file() and not contested:
            contested = True
            raise PermissionError("The child still holds the renamed file.")
        return read_text(path, *args, **kwargs)

    def check(sock: socket.socket, address: tuple[str, int]) -> None:
        nonlocal first
        if first:
            first = False
            for port in (library.client.port, library.browser_port):
                with socket.socket() as contender, pytest.raises(OSError):
                    contender.bind(("127.0.0.1", port))
        connect(sock, address)

    monkeypatch.setattr(Path, "read_text", opening)
    monkeypatch.setattr(socket.socket, "connect", check)
    with automation_server(library):
        assert contested and not first


def test_a_probe_connected_to_itself_is_not_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    with socket.socket() as client:
        client.bind(("127.0.0.1", 0))
        port = client.getsockname()[1]
        monkeypatch.setattr(socket, "create_connection", lambda *args, **kwargs: client)
        monkeypatch.setattr(socket.socket, "getpeername", socket.socket.getsockname)
        monkeypatch.setattr(socket.socket, "sendall", lambda *args: pytest.fail("sent to itself"))
        with pytest.raises(UnverifiedPeer):
            Loopback(port, {}).request("GET", "/v1/status/busy")


@pytest.fixture
def confirmed(monkeypatch: pytest.MonkeyPatch) -> list[WriteConfirmationSpec]:
    previews: list[WriteConfirmationSpec] = []

    def confirm(_window: MainWindow, spec: WriteConfirmationSpec, **_options: object) -> bool:
        previews.append(spec)
        return True

    monkeypatch.setattr(review_apply_controller, "confirm_write", confirm)
    monkeypatch.setattr(server_review_apply, "confirm_write", confirm)
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes
    )
    return previews


def _title_and_date(path: Path) -> tuple[str, str]:
    tags = ID3(path)
    return str(tags["TIT2"]), str(tags["TDRC"])


def _visible_status(window: MainWindow) -> str:
    return window.review_page.review_action_status.text()


def _wait_for_apply(
    setup: OwnerSetup,
    window: MainWindow,
    previews: list[WriteConfirmationSpec],
    *,
    blocked: str | None = None,
    original: bytes | None = None,
) -> None:
    def settled() -> bool:
        message = _visible_status(window)
        if blocked is not None and blocked.casefold() in message.casefold():
            assert setup.seeded.source_path.read_bytes() == original
            raise ReviewRouteGap(message)
        return not window.review_apply_controller.busy() and bool(previews)

    try:
        setup.qtbot.waitUntil(
            settled,
            timeout=35_000,
        )
    except QtTimeout:
        pytest.fail(f"Apply stopped before confirmation. Review says: {_visible_status(window)}")


def _wait_for_approval(setup: OwnerSetup, window: MainWindow) -> Any:
    controller = window.review_approvals_controller
    setup.qtbot.waitUntil(
        lambda: not controller.busy() and bool(_visible_status(window)),
        timeout=20_000,
    )
    decision = setup.approval()
    assert decision is not None, _visible_status(window)
    return decision


@pytest.mark.parametrize(
    "route",
    [
        "approve",
        "approve and apply",
    ],
)
def test_a_fuller_date_survives_desktop_review_while_the_server_writes(
    setup: OwnerSetup, confirmed: list[WriteConfirmationSpec], route: str
) -> None:
    path = setup.seeded.source_path
    original = path.read_bytes()
    title_before, date_before = _title_and_date(path)
    assert date_before == _FILE_DATE
    with setup.desktop() as window:
        setup.select(window)
        page = window.review_page
        choice = page.approve_button if route == "approve" else page.approve_and_apply_button
        setup.qtbot.waitUntil(choice.isEnabled, timeout=10_000)
        choice.click()

        if route == "approve":
            assert _wait_for_approval(setup, window).proposed_date == date_before
            assert path.read_bytes() == original
            args = {"path": str(path), "candidate_id": setup.seeded.candidate_id}
            preview = setup.operation("review.apply.preview", **args)
            setup.operation(
                "review.apply.execute", **args, confirmation_id=preview["confirmation_id"]
            )
        else:
            _wait_for_apply(setup, window, confirmed)
            assert confirmed[-1].confirm_label == "Apply changes"
        assert _title_and_date(path) == ("Synthetic Verified Title", date_before), _visible_status(
            window
        )
        assert title_before != _title_and_date(path)[0]
        assert _visible_status(window)


@pytest.mark.parametrize("library", [{"release_date": "1987-12-05"}], indirect=True)
@pytest.mark.parametrize("keep", [False, True], ids=["proposed date", "keep file date"])
def test_the_day_chosen_in_desktop_review_is_the_day_written_by_the_server(
    setup: OwnerSetup, confirmed: list[WriteConfirmationSpec], keep: bool
) -> None:
    path = setup.seeded.source_path
    with setup.desktop() as window:
        setup.select(window)
        current = window.findChild(QLabel, "currentDateValue")
        proposed = window.findChild(QLabel, "proposedDateValue")
        assert current is not None and current.text() == _FILE_DATE
        assert proposed is not None and proposed.text() == "1987-12-05"
        keep_date = window.review_page.lock_date_field_checkbox
        assert keep_date.isEnabled() and not keep_date.isChecked()
        if keep:
            keep_date.click()
            assert keep_date.isChecked()
        window.review_page.approve_and_apply_button.click()
        _wait_for_apply(setup, window, confirmed)
        assert _title_and_date(path)[1] == (_FILE_DATE if keep else "1987-12-05")
        assert _visible_status(window)


def test_a_browser_decision_preserves_the_date_and_waits_for_the_agents_apply(
    setup: OwnerSetup,
) -> None:
    path = setup.seeded.source_path
    original = path.read_bytes()
    browser = setup.browser()
    (row,) = browser.request("GET", "/review/api/queue?state=decide").document()["rows"]
    detail = browser.request("GET", f"/review/api/rows/{row['ref']}").document()
    decision = browser.request(
        "POST",
        "/review/api/decide",
        {"action": "approve", "ref": row["ref"], "precondition": detail["precondition"]},
    ).document()
    assert decision["result"] == "approved"
    assert setup.approval().proposed_date == _FILE_DATE
    assert path.read_bytes() == original
    arguments = {"path": str(path), "candidate_id": setup.seeded.candidate_id}
    preview = setup.operation("review.apply.preview", **arguments)
    applied = setup.operation(
        "review.apply.execute", **arguments, confirmation_id=preview["confirmation_id"]
    )
    assert applied
    assert _title_and_date(path) == ("Synthetic Verified Title", _FILE_DATE)


@pytest.mark.usefixtures("confirmed")
@pytest.mark.parametrize(
    "library",
    [{"query_summary": ORIGINAL_ALBUM_VERIFICATION_MARKER}],
    indirect=True,
)
def test_approve_all_does_not_drop_the_file_date_when_the_server_owns_writes(
    setup: OwnerSetup,
) -> None:
    path = setup.seeded.source_path
    original = path.read_bytes()
    with setup.desktop() as window:
        setup.select(window)
        window.review_approvals_controller.approve_all_proposals()
        if _READ_ONLY in _visible_status(window):
            assert setup.approval() is None and path.read_bytes() == original
            raise ReviewRouteGap(_visible_status(window))
        decision = _wait_for_approval(setup, window)
        assert decision.proposed_date == _FILE_DATE
        assert path.read_bytes() == original
        assert _visible_status(window)
    arguments = {"path": str(path), "candidate_id": setup.seeded.candidate_id}
    preview = setup.operation("review.apply.preview", **arguments)
    setup.operation("review.apply.execute", **arguments, confirmation_id=preview["confirmation_id"])
    assert _title_and_date(path) == ("Synthetic Verified Title", _FILE_DATE)


def test_a_cover_chosen_in_the_read_only_desktop_is_saved_by_the_writer(setup: OwnerSetup) -> None:
    path = setup.seeded.source_path
    original = path.read_bytes()
    original_cover = _embedded(path)
    with setup.desktop() as window:
        setup.select(window)
        _choose_cover(window)
        page = window.review_page
        button = page.approve_button
        assert button.isEnabled(), button.toolTip()
        button.click()
        _wait_for_approval(setup, window)
        assert path.read_bytes() == original
        assert _embedded(path) == original_cover
        assert "cover saved" in _visible_status(window).casefold()


def test_read_only_desktop_remembers_columns_and_page_size_after_reopen(setup: OwnerSetup) -> None:
    with setup.desktop() as window:
        window.navigation.setCurrentRow(Workspace.DUPLICATES)
        workspace = window.duplicates_workspace
        header = workspace.group_list.horizontalHeader()
        workspace.group_preferences.set_page_size(50)
        header.moveSection(header.visualIndex(2), 0)
        workspace.flush_layout_preferences()
        table_widgets._layout_saver().submit(lambda: None).result(timeout=10)
        layouts = LocalLayoutStore(setup.seeded.app_paths.data_dir / "list-layouts.json")
        stored = layouts.list_layout(
            window._session_factory,
            "duplicate-compare-book",
            table_widgets.table_column_ids(workspace.group_sort),
        )
        assert stored is not None and stored.page_size == 50

    with setup.desktop() as window:
        window.navigation.setCurrentRow(Workspace.DUPLICATES)
        workspace = window.duplicates_workspace
        assert workspace.group_preferences.page_size == 50
        assert workspace.group_list.horizontalHeader().logicalIndex(0) == 2


def test_read_only_database_backup_finishes_and_the_writer_records_its_outcome(
    setup: OwnerSetup,
    monkeypatch: pytest.MonkeyPatch,
    confirmed: list[WriteConfirmationSpec],
) -> None:
    selected = setup.seeded.root / "operator-backup.sqlite3"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(selected), ""))

    with setup.desktop() as window:
        pane = window.settings_controls
        assert pane.database_backup_button.isEnabled(), pane.database_maintenance_blocked.text()
        pane.database_backup_button.click()
        status = pane.database_maintenance_status
        setup.qtbot.waitUntil(lambda: "verified" in status.text().casefold(), timeout=30_000)
        setup.qtbot.waitUntil(lambda: not window.maintenance_controller.job.active(), timeout=8000)
        assert window.database_writer_state == "read_only"
        assert inspect_application_database(selected).status == "ok"

        capture = (setup.seeded.root / "server.log").read_text(encoding="utf-8")
        assert capture.count('"POST /v1/operations/maintenance.activity.record ') == 2
        selected_events = [
            item
            for item in WorkflowActivityEventStore(setup.sessions).list_recent()
            if item.source_path == f"{MAINTENANCE_SCOPE}{selected}"
        ]
        assert [item.event_type for item in selected_events] == ["COMPLETED", "STARTED"]
        assert selected_events[0].operation_id == selected_events[1].operation_id
        assert not setup.desktop_writes


def test_read_only_database_restore_explains_when_it_can_run(
    setup: OwnerSetup, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = setup.seeded.app_paths
    maintenance = DatabaseMaintenanceService(paths.database_path, paths.data_dir)
    opened: list[bool] = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_a, **_k: (opened.append(True), ""))
    with setup.desktop() as window:
        pane = window.settings_controls
        assert not pane.database_restore_button.isEnabled()
        assert "would wait until the server restarts" in pane.database_maintenance_blocked.text()
        window.maintenance_controller._schedule_database_restore()
        assert "Take over writing" in pane.database_maintenance_status.text()
    assert opened == []
    assert maintenance.pending_restore() is None


@pytest.mark.parametrize(
    "route",
    [
        "apply bar",
        "combined",
        "agent",
    ],
)
def test_a_saved_cover_reaches_the_file_through_the_server_after_restarting(
    library: OwnerSetup, confirmed: list[WriteConfirmationSpec], route: str
) -> None:
    path = library.seeded.source_path
    original = path.read_bytes()
    # First prove the writer-side approval with the same UI and synthetic cover. Then close the
    # desktop, start the server with that approval on disk, and reopen as a read-only desktop.
    with library.desktop(local=True) as window:
        library.select(window)
        _choose_cover(window)
        window.review_page.approve_button.click()
        assert _wait_for_approval(library, window).proposed_date == _FILE_DATE
        approved_cover = window.review_selection.artwork_payload
        assert approved_cover is not None
        expected_image = approved_cover.data
        assert path.read_bytes() == original
    with automation_server(library):
        if route == "agent":
            arguments = {"path": str(path), "candidate_id": library.seeded.candidate_id}
            preview = library.operation("review.apply.preview", **arguments)
            (cover,) = preview["saved_covers"]
            assert cover["path"] == str(path)
            assert cover["picture_sha256"] == hashlib.sha256(expected_image).hexdigest()
            result = library.operation(
                "review.apply.execute",
                **arguments,
                confirmation_id=preview["confirmation_id"],
                saved_cover_decisions=[cover["decision_id"]],
            )
            assert result["saved_covers"]["embedded_count"] == 1
        else:
            with library.desktop() as window:
                library.select(window)
                if route == "apply bar":
                    button = window.review_workspace.apply_bar.apply_button
                else:
                    button = window.review_page.approve_and_apply_button
                assert button.isEnabled(), button.toolTip()
                button.click()
                _wait_for_apply(
                    library,
                    window,
                    confirmed,
                    blocked=_READ_ONLY if route == "apply bar" else None,
                    original=original,
                )
                assert _visible_status(window)
                assert any(row.kind == "covers" for row in confirmed[-1].rows)
        assert _title_and_date(path) == ("Synthetic Verified Title", _FILE_DATE)
        assert _embedded(path) == expected_image


@pytest.mark.parametrize("choice", ["saved", "unsaved", "keep"])
def test_one_saved_cover_obeys_the_read_only_desktop_choice(
    library: OwnerSetup,
    confirmed: list[WriteConfirmationSpec],
    monkeypatch: pytest.MonkeyPatch,
    choice: str,
) -> None:
    path = library.seeded.source_path
    original = path.read_bytes()
    original_cover = _embedded(path)
    with library.desktop(local=True) as window:
        library.select(window)
        _choose_cover(window)
        window.review_page.approve_button.click()
        _wait_for_approval(library, window)
        saved_image = window.review_selection.artwork_payload
        assert saved_image is not None and saved_image.data != original_cover

    submitted: list[dict[str, Any]] = []
    run = DesktopServer.run_operation

    def record_server_operation(
        writer: DesktopServer, operation: str, arguments: Mapping[str, Any], **options: Any
    ) -> dict[str, Any]:
        submitted.append(dict(arguments))
        return run(writer, operation, arguments, **options)

    monkeypatch.setattr(DesktopServer, "run_operation", record_server_operation)
    with automation_server(library):
        preview = library.operation(
            "review.apply.preview", path=str(path), candidate_id=library.seeded.candidate_id
        )
        (saved,) = preview["saved_covers"]
        with library.desktop() as window:
            library.select(window)
            library.qtbot.waitUntil(
                lambda: window.review_selection.artwork_payload is not None, timeout=20_000
            )
            shown = window.review_selection.artwork_payload
            assert shown is not None and shown.data == saved_image.data
            if choice == "unsaved":
                window.review_selection.artwork_payload = replace(shown, data=shown.data + b"\0")
            elif choice == "keep":
                window.review_page.keep_current_artwork_checkbox.setChecked(True)
                assert window.review_page.keep_current_artwork_checkbox.isChecked()
            window.review_apply_controller.apply_review_selection()
            if choice == "unsaved":
                library.qtbot.waitUntil(
                    lambda: (
                        bool(confirmed)
                        or "Approve it first to save this cover" in _visible_status(window)
                    ),
                    timeout=20_000,
                )
                assert "Approve it first to save this cover" in _visible_status(window)
                assert not confirmed and not submitted
                assert path.read_bytes() == original
                return
            _wait_for_apply(library, window, confirmed)
            (arguments,) = submitted
            added_rows = [row for row in confirmed[-1].rows if row.kind == "covers"]
            if choice == "keep":
                assert arguments.get("withdraw_saved_cover_decisions") == [saved["decision_id"]]
                assert arguments.get("saved_cover_decisions") == []
                assert not added_rows
                assert _embedded(path) == original_cover
                assert library.operation("review.saved_covers.preview")["owed_count"] == 0
                assert library.operation("review.saved_covers.catch_up")["status"] == "nothing_owed"
                assert _embedded(path) == original_cover
            else:
                assert arguments["saved_cover_decisions"] == [saved["decision_id"]]
                assert not arguments.get("withdraw_saved_cover_decisions")
                (row,) = added_rows
                assert row.file == str(path)
                assert _embedded(path) == saved_image.data
            assert _title_and_date(path) == ("Synthetic Verified Title", _FILE_DATE)


@pytest.mark.parametrize("library", [{"second": True}], indirect=True)
def test_bulk_apply_from_a_reopened_desktop_keeps_the_saved_cover(
    library: OwnerSetup, confirmed: list[WriteConfirmationSpec]
) -> None:
    assert library.second is not None
    path = library.seeded.source_path
    other, candidate = library.second
    original_cover = _embedded(path)
    with library.desktop(local=True) as window:
        library.select(window)
        _choose_cover(window)
        window.review_page.approve_button.click()
        _wait_for_approval(library, window)
        picture = window.review_selection.artwork_payload
        assert picture is not None and _embedded(path) == original_cover

    with automation_server(library):
        library.operation("review.approve", path=str(other), candidate_id=candidate)
        with library.desktop() as window:
            library.select(window)
            _select(window, (_row_of(window, path), _row_of(window, other)))
            window.review_apply_controller.apply_review_selection()
            _wait_for_apply(library, window, confirmed)
            assert _visible_status(window)
            (cover,) = [row for row in confirmed[-1].rows if row.kind == "covers"]
            assert cover.file == str(path)
            assert cover.after == f"Saved cover ({picture.width} \u00d7 {picture.height})"
        assert _title_and_date(path) == ("Synthetic Verified Title", _FILE_DATE)
        assert str(ID3(other)["TIT2"]) == "Second reviewed title"
        assert _embedded(path) == picture.data


def _run_full_auto(setup: OwnerSetup) -> dict[str, Any]:
    path = setup.seeded.source_path
    arguments = {"paths": [str(path)]}
    preview = setup.operation("library.full_auto.preview", **arguments)
    apply_arguments = {**arguments, "confirmation_id": preview["confirmation_id"]}
    submitted = setup.client.request(
        "POST",
        "/v1/operations/runs/submit",
        {"operation": "library.full_auto.execute", "arguments": apply_arguments},
    ).document()
    run_id = submitted["run_id"]
    result: dict[str, Any] = {}

    def finished() -> bool:
        result.update(setup.client.request("GET", f"/v1/operations/runs/{run_id}").document())
        return result["status"] in {"completed", "failed", "cancelled", "interrupted", "paused"}

    setup.qtbot.waitUntil(finished, timeout=60_000)
    assert result["status"] == "completed", result
    return result["result"]


@pytest.mark.parametrize("library", [{"online": True}], indirect=True)
def test_unattended_full_auto_writes_tags_and_keeps_the_fuller_date(setup: OwnerSetup) -> None:
    path = setup.seeded.source_path
    assert setup.approval() is None
    result = _run_full_auto(setup)
    assert result["applied_count"] == 1, result["items"]
    assert _title_and_date(path) == ("Synthetic Source", _FILE_DATE)
    assert [str(frame) for frame in ID3(path).getall("TCOM")] == ["Mira North"]


@pytest.mark.parametrize("library", [{"online": True}], indirect=True)
def test_unattended_full_auto_uses_the_review_cover_after_restart(
    library: OwnerSetup,
) -> None:
    path = library.seeded.source_path
    original_cover = _embedded(path)
    with library.desktop(local=True) as window:
        library.select(window)
        _choose_cover(window)
        window.review_page.approve_button.click()
        assert _wait_for_approval(library, window).proposed_date == _FILE_DATE
        picture = window.review_selection.artwork_payload
        assert picture is not None and _embedded(path) == original_cover
    with automation_server(library):
        result = _run_full_auto(library)
        assert result["applied_count"] == 1, result["items"]
        assert _title_and_date(path) == ("Synthetic Source", _FILE_DATE)
        assert [str(frame) for frame in ID3(path).getall("TCOM")] == ["Mira North"]
        assert _embedded(path) == picture.data, result["items"]


@pytest.mark.parametrize("library", [{"spelling_only": True}], indirect=True)
@pytest.mark.parametrize(
    "keep",
    [
        pytest.param(
            False,
            id="apply exact spelling",
        ),
        pytest.param(True, id="keep exact spelling"),
    ],
)
def test_spelling_only_changes_are_visible_and_require_an_apply(
    setup: OwnerSetup, confirmed: list[WriteConfirmationSpec], keep: bool
) -> None:
    path = setup.seeded.source_path
    original = path.read_bytes()
    current, date = _title_and_date(path)
    proposed = current.upper()
    assert current != proposed
    with setup.desktop() as window:
        setup.select(window)
        assert window.review_selection.candidate_has_metadata_changes
        page = window.review_page
        assert page.lock_title_field_checkbox.isEnabled()
        page.lock_title_field_checkbox.setChecked(keep)
        page.approve_button.click()
        if keep:
            # Merged with the review approvals part (bus 0166, H4: "Every Keep ticked -> Up to
            # date" uses Approve as is): with its one change kept, the song is confirmed as it
            # is through the server, not approved with the title locked.
            controller = window.review_approvals_controller
            setup.qtbot.waitUntil(
                lambda: not controller.busy() and "as is" in _visible_status(window),
                timeout=20_000,
            )
            assert "nothing was written" in _visible_status(window)
        else:
            assert _wait_for_approval(setup, window).proposed_title == proposed
        assert path.read_bytes() == original
        bar = window.review_workspace.apply_bar
        if keep:
            assert not bar.apply_button.isEnabled()
            assert _title_and_date(path) == (current, date)
        else:
            setup.qtbot.waitUntil(bar.apply_button.isEnabled, timeout=10_000)
            bar.apply_button.click()
            _wait_for_apply(setup, window, confirmed, blocked=_READ_ONLY, original=original)
            assert _title_and_date(path) == (proposed, date), _visible_status(window)
            assert _visible_status(window)


@pytest.mark.parametrize("library", [{"second": True}], indirect=True)
@pytest.mark.parametrize(
    "primary",
    [
        pytest.param(True, id="primary Apply"),
        pytest.param(
            False,
            id="Bulk Apply button",
        ),
    ],
)
def test_bulk_apply_keeps_the_first_dates_precision(
    setup: OwnerSetup, confirmed: list[WriteConfirmationSpec], primary: bool
) -> None:
    assert setup.second is not None
    first = (setup.seeded.source_path, setup.seeded.candidate_id)
    second = setup.second
    for path, candidate_id in (first, second):
        setup.operation("review.approve", path=str(path), candidate_id=candidate_id)
    original = {path: path.read_bytes() for path, _ in (first, second)}
    with setup.desktop() as window:
        setup.select(window)
        _select(window, tuple(_row_of(window, path) for path, _ in (first, second)))
        if primary:
            window.review_apply_controller.apply_review_selection()
        else:
            button = window.review_page.bulk_apply_button
            assert button.isEnabled(), button.toolTip()
            button.click()
        try:
            _wait_for_apply(
                setup, window, confirmed, blocked=_READ_ONLY, original=original[first[0]]
            )
        except ReviewRouteGap:
            assert second[0].read_bytes() == original[second[0]]
            raise
        assert _title_and_date(first[0]) == ("Synthetic Verified Title", _FILE_DATE)
        assert str(ID3(second[0])["TIT2"]) == "Second reviewed title"
        assert _visible_status(window)


@pytest.mark.parametrize(
    "stale",
    [
        pytest.param(False, id="same approval"),
        pytest.param(True, id="approval withdrawn"),
    ],
)
def test_queued_desktop_apply_is_bound_to_what_the_server_confirmed(
    setup: OwnerSetup, confirmed: list[WriteConfirmationSpec], stale: bool
) -> None:
    path = setup.seeded.source_path
    original = path.read_bytes()
    with setup.desktop() as window:
        setup.select(window)
        controller = window.review_apply_controller
        plex = window.plex_sync_controller
        plex.sync_job.thread = QThread(window)  # a conflicting job, without any provider I/O
        try:
            window.review_approvals_controller.approve_and_apply_selected()
            setup.qtbot.waitUntil(
                lambda: controller.has_queued_review_actions() and len(confirmed) == 2,
                timeout=30_000,
            )
            assert path.read_bytes() == original
            assert (
                "wait" in _visible_status(window).casefold()
                or "queued" in _visible_status(window).casefold()
            )
            if stale:
                approval = setup.approval()
                assert approval is not None
                result = setup.operation(
                    "review.unapprove", path=str(path), approval_id=approval.id
                )
                assert result["withdrawn"]
        finally:
            plex.sync_job.thread = None
        setup.qtbot.waitUntil(
            lambda: not controller.has_queued_review_actions() and not controller.busy(),
            timeout=40_000,
        )
        if stale:
            assert path.read_bytes() == original
            message = _visible_status(window)
            assert "Apply was dropped" in message
            assert "check the current proposal" in message
        else:
            assert _title_and_date(path) == ("Synthetic Verified Title", _FILE_DATE)
            assert _visible_status(window)


@pytest.mark.parametrize(
    "library", [{"second": True, "plex": True, "refuse_second": True}], indirect=True
)
def test_a_stopped_bulk_apply_restores_exactly_the_bytes_and_fake_plex_history_once(
    setup: OwnerSetup,
) -> None:
    assert setup.second is not None
    paths = ((setup.seeded.source_path, setup.seeded.candidate_id), setup.second)
    original = {path: path.read_bytes() for path, _ in paths}
    selections = [{"path": str(path), "candidate_id": candidate} for path, candidate in paths]
    for selection in selections:
        setup.operation("review.approve", **selection)
    preview = setup.operation("review.apply.bulk_preview", selections=selections)
    stopped = setup.client.request(
        "POST",
        "/v1/operations/review.apply.bulk_execute",
        {
            "arguments": {
                "selections": selections,
                "confirmation_id": preview["confirmation_id"],
                "source_removal_confirmation_id": preview["source_removal_confirmation_id"],
            }
        },
        timeout=40,
    )
    assert stopped.status == 409, stopped.text
    detail = json.loads(stopped.text)["detail"]
    assert (setup.seeded.root / "second-member-refused").is_file(), detail
    assert "Bulk Apply stopped" in detail["message"]
    assert "The file already written stays written" in detail["message"]
    first, second = (path for path, _ in paths)
    assert not first.exists()
    assert second.read_bytes() == original[second]
    state_path = setup.seeded.root / "fake-plex-state.json"
    kept = json.loads(state_path.read_text(encoding="utf-8"))
    middle = kept["playlist"][1]
    assert kept["playlist"] == ["90", middle, "92"]
    (receipt,) = detail["stopped"]["kept"]
    assert receipt["source"] == str(first)
    local_target = Path(receipt["target"])
    fake_target = "/music/" + local_target.relative_to(setup.seeded.media_directory).as_posix()
    assert kept["paths"][middle] == fake_target
    assert _title_and_date(local_target) == ("Synthetic Verified Title", _FILE_DATE)
    assert kept["ratings"][middle] == 8.0 and kept["plays"][middle] == 5
    operation = {"operation_id": detail["operation_id"]}
    undo = setup.operation("review.stopped_batch_undo.preview", **operation)
    assert undo["offered"] and len(undo["files"]) == 1
    arguments = {**operation, "confirmation_id": undo["confirmation_id"]}
    restored = setup.operation("review.stopped_batch_undo.execute", **arguments)
    assert restored["undone_count"] == 1 and restored["failed_count"] == 0
    assert {path: path.read_bytes() for path, _ in paths} == original

    state_path = setup.seeded.root / "fake-plex-state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    middle = state["playlist"][1]
    assert state["playlist"] == ["90", middle, "92"]
    assert state["paths"][middle].endswith("/" + first.name)
    assert not setup.operation("review.stopped_batch_undo.preview", **operation)["offered"]
    assert json.loads(state_path.read_text(encoding="utf-8"))["writes"] == state["writes"]


@pytest.mark.parametrize("library", [{"second": True, "plex": True}], indirect=True)
def test_an_apply_beside_fake_plex_completes_with_its_saved_cover(
    library: OwnerSetup, confirmed: list[WriteConfirmationSpec]
) -> None:
    assert library.second is not None
    other, candidate = library.second
    path = library.seeded.source_path
    with library.desktop(local=True) as window:
        library.select(window)
        _choose_cover(window)
        window.review_page.approve_button.click()
        _wait_for_approval(library, window)
        picture = window.review_selection.artwork_payload
        assert picture is not None
        assert _embedded(path) != picture.data

    with automation_server(library), ThreadPoolExecutor(max_workers=1) as requests:
        library.operation("review.approve", path=str(other), candidate_id=candidate)
        arguments = {"path": str(other), "candidate_id": candidate}
        preview = library.operation("review.apply.preview", **arguments)
        arguments["confirmation_id"] = preview["confirmation_id"]

        hold = library.seeded.root / "hold-plex"
        hold.touch(exist_ok=False)
        in_progress = requests.submit(
            library.operation, "review.apply.execute", timeout=90, **arguments
        )
        try:
            library.qtbot.waitUntil((library.seeded.root / "plex-entered").is_file, timeout=35_000)
            assert not in_progress.done()
            with library.desktop() as window:
                library.select(window)
                window.review_apply_controller.apply_review_selection()
                _wait_for_apply(library, window, confirmed)
                assert _embedded(path) == picture.data, _visible_status(window)
                assert not in_progress.done()
        finally:
            hold.unlink(missing_ok=True)
        assert in_progress.result(timeout=35)


def test_browser_apply_keeps_the_saved_cover_with_its_exact_desktop_consent(
    library: OwnerSetup,
) -> None:
    path = library.seeded.source_path
    original_cover = _embedded(path)
    with library.desktop(local=True) as window:
        library.select(window)
        _choose_cover(window)
        window.review_page.approve_button.click()
        _wait_for_approval(library, window)
        picture = window.review_selection.artwork_payload
        assert picture is not None and _embedded(path) == original_cover
    with automation_server(library):
        status = library.client.request("GET", "/v1/status/busy").document()
        binding = status["desktop_writer_binding"]
        assert binding
        desktop = Loopback(
            library.client.port,
            {
                **library.client.headers,
                DESKTOP_WRITER_HEADER: binding,
                DESKTOP_VERSION_HEADER: status["application_version"],
            },
        )
        launch = desktop.request(
            "POST", "/v1/review-browser/launch", {"family": "ipv4", "desktop_apply": True}
        ).document()
        native = {"desktop_review": launch["desktop_review"]}
        browser = library.browser(launch)
        rows = browser.request("GET", "/review/api/queue?state=approved").document()["rows"]
        (row,) = rows
        before = path.read_bytes()
        offered = browser.request(
            "POST", "/review/api/apply/preview", {"refs": [row["ref"]]}
        ).document()
        (offered_track,) = offered["rows"]
        assert offered_track["cover"]
        preview = offered["preview"]
        browser.request("POST", "/review/api/apply/verify", {"preview": preview}).document()
        endpoint = "/v1/review-browser/apply/verification"
        challenge = desktop.request("POST", endpoint, native).document()["pending"]
        assert challenge is not None and challenge["count"] == 1
        desktop.request(
            "POST", endpoint, {**native, "challenge": challenge["challenge"], "approved": True}
        ).document()
        grant = browser.request("POST", "/review/api/apply/state", {"preview": preview}).document()[
            "grant"
        ]
        assert path.read_bytes() == before
        result = browser.request(
            "POST",
            "/review/api/apply/confirm",
            {"preview": preview, "grant": grant, "retire_originals": False},
        ).document()
        job = result["job"]
        assert job
        settled: dict[str, Any] = {}

        def finished() -> bool:
            settled.update(browser.request("GET", f"/review/api/jobs/{job}").document()["job"])
            return settled["status"] not in {"queued", "running"}

        library.qtbot.waitUntil(finished, timeout=45_000)
        assert settled["status"] == "completed", settled
        assert _title_and_date(path) == ("Synthetic Verified Title", _FILE_DATE)
        assert _embedded(path) == picture.data


@pytest.mark.parametrize("library", [{"second": True}], indirect=True)
@pytest.mark.parametrize("sound", ["unknown", "missing", "matching"])
def test_bulk_apply_refuses_the_same_changed_file_in_both_writer_routes(
    library: OwnerSetup, monkeypatch: pytest.MonkeyPatch, sound: str
) -> None:
    assert library.second is not None
    first = library.seeded.source_path
    other, candidate = library.second
    originals = {path: path.read_bytes() for path in (first, other)}
    original_stat = other.stat()
    changed = originals[other] + b"synthetic edit while approving changes"
    confirms: list[WriteConfirmationSpec] = []
    root = library.seeded.root
    compared = root / "compared"
    if sound != "unknown":
        with library.sessions.begin() as session:
            row = next(
                row
                for row in session.scalars(select(InventoryRecordModel))
                if Path(row.path) == other
            )
            row.fingerprint_state = "ready"
            row.fingerprint, row.fingerprint_duration_seconds = _PRINT, 52.0
        (root / "test-fpcalc").write_text(_PRINT if sound == "matching" else "", encoding="ascii")
        install_recording_check(root, monkeypatch)

    def confirm(_parent: MainWindow, spec: WriteConfirmationSpec, **_options: object) -> bool:
        confirms.append(spec)
        compared.unlink(missing_ok=True)
        other.write_bytes(changed)
        return True

    monkeypatch.setattr(review_apply_controller, "confirm_write", confirm)
    monkeypatch.setattr(server_review_apply, "confirm_write", confirm)

    def apply_and_read(window: MainWindow, *, server: bool) -> None:
        from beatneat.application.metadata_mutation import receipt_from_event

        file_journal = FileTransactionEventStore(library.sessions)
        batch_journal = BulkFileTransactionEventStore(library.sessions)
        library.select(window)
        _select(window, (_row_of(window, first), _row_of(window, other)))
        previous_count = len(confirms)
        window.review_apply_controller.apply_review_selection()
        library.qtbot.waitUntil(
            lambda: len(confirms) > previous_count and not window.review_apply_controller.busy(),
            timeout=35_000,
        )
        assert len(confirms) == previous_count + 1
        # Matching audio cannot authorize a different file. The server can keep the
        # independently verified tag edit. The local two-file plan stops as a whole.
        assert other.read_bytes() == changed
        events = file_journal.list_recent(limit=50)
        if server:
            assert str(ID3(first)["TIT2"]) == "Synthetic Verified Title"
            (commit,) = [event for event in events if event.event_type == "COMMITTED"]
            assert {event.operation_id for event in events} == {commit.operation_id}
            receipt = receipt_from_event(commit)
            assert receipt.source_path == receipt.target_path == first
            assert receipt.backup_path.read_bytes() == originals[first]
        else:
            assert first.read_bytes() == originals[first]
            assert not events
        assert not batch_journal.list_recent(limit=50)
        assert not file_journal.list_incomplete() and not batch_journal.list_incomplete()
        window.history_controller.reload_recovery_attention_history()
        assert not any(
            row.destination == "recovery_attention" or "bulk apply" in row.label.casefold()
            for row in window.needs_you.rows()
        )
        if server:
            # A changed identity alone excludes this song from the narrower plan.
            assert not compared.exists()
        elif sound != "unknown":
            assert compared.read_text(encoding="utf-8") == other.name
        label = window.review_page.review_action_status
        detail = f"{label.text()} {label.toolTip()}"
        assert other.name in detail and str(other.parent) not in detail, detail
        assert "changed" in detail.casefold(), detail

    def restore() -> None:
        other.write_bytes(originals[other])
        os.utime(other, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))

    try:
        with library.desktop(local=True) as window:
            library.select(window)
            window.review_page.approve_button.click()
            _wait_for_approval(library, window)
            apply_and_read(window, server=False)
            assert not _reservations(library.seeded.backup_directory)
        restore()
        with automation_server(library), library.desktop() as window:
            apply_and_read(window, server=True)
            if sound != "matching":
                reply = library.client.request(
                    "POST",
                    "/v1/operations/review.apply.preview",
                    {"arguments": {"path": str(other), "candidate_id": candidate}},
                )
                assert reply.status == 409
                error = json.loads(reply.text)["detail"]
                assert error["error"] == "write_refused"
                assert error["write_refusal"]["reason"] == "source_changed"
                for text in (error["message"], error["write_refusal"]["message"]):
                    assert other.name in text and str(other.parent) not in text
    finally:
        restore()


@pytest.mark.parametrize("library", [{"second": True}], indirect=True)
def test_bulk_apply_changed_after_intent_keeps_the_stopped_batch_in_activity(
    library: OwnerSetup, monkeypatch: pytest.MonkeyPatch, confirmed: list[WriteConfirmationSpec]
) -> None:
    assert library.second is not None
    first, other = library.seeded.source_path, library.second[0]
    expected = {path: path.read_bytes() for path in (first, other)}
    batches = BulkFileTransactionEventStore(library.sessions)
    files = FileTransactionEventStore(library.sessions)
    checkpoint = BulkMetadataMutationExecutor._review_checkpoint
    edited: list[Path] = []

    def change_first(executor: BulkMetadataMutationExecutor, path: Path) -> Any:
        # Race the exact source check, after the batch intent and before its first write.
        assert [entry.event_type for entry in batches.list_recent(limit=50)] == ["INTENT_RECORDED"]
        assert not edited
        edited.append(path)
        expected[path] += b"synthetic edit after intent"
        path.write_bytes(expected[path])
        return checkpoint(executor, path)

    monkeypatch.setattr(BulkMetadataMutationExecutor, "_review_checkpoint", change_first)
    with library.desktop(local=True) as window:
        library.select(window)
        window.review_page.approve_button.click()
        _wait_for_approval(library, window)
        _select(window, (_row_of(window, first), _row_of(window, other)))
        window.review_apply_controller.apply_review_selection()
        library.qtbot.waitUntil(
            lambda: bool(confirmed) and not window.review_apply_controller.busy(),
            timeout=35_000,
        )
        assert len(confirmed) == len(edited) == 1
        assert {path: path.read_bytes() for path in expected} == expected
        assert not files.list_incomplete() and not batches.list_incomplete()
        events = batches.list_recent(limit=50)
        assert [event.event_type for event in events] == ["RECOVERY_REQUIRED", "INTENT_RECORDED"]
        assert not any(
            event.event_type in {"COMMITTED", "RECOVERED_COMMITTED"}
            for event in files.list_recent(limit=50)
        )
        attempt = events[0].operation_id
        window.navigation.setCurrentRow(Workspace.ACTIVITY)
        window.activity_controller.refresh()
        window.history_controller.reload_recovery_attention_history()
        entries = [
            entry
            for entry in window.activity_controller.workspace.visible_entries()
            if attempt in entry.operation_ids
        ]
        assert entries and any(edited[0].name in entry.detail for entry in entries)


@pytest.mark.parametrize("library", [{"plex": True}], indirect=True)
def test_reopened_desktop_shows_the_review_apply_still_running_on_the_server(
    setup: OwnerSetup, confirmed: list[WriteConfirmationSpec]
) -> None:
    path = setup.seeded.source_path
    before = path.read_bytes()
    setup.operation("review.approve", path=str(path), candidate_id=setup.seeded.candidate_id)
    hold = setup.seeded.root / "hold-plex"
    hold.touch()
    try:
        with setup.desktop() as window:
            setup.select(window)
            window.review_apply_controller.apply_selected_file_changes()
            setup.qtbot.waitUntil((setup.seeded.root / "plex-entered").is_file, timeout=35_000)
            assert confirmed and path.read_bytes() != before
            assert window.close()
        with setup.desktop() as window:
            window.navigation.setCurrentRow(Workspace.HOME)

            def still_running() -> bool:
                return any(
                    view.state == "running"
                    and view.name == "Applying Review changes"
                    and view.where == "server"
                    for view in window.home_workspace.running_views()
                )

            setup.qtbot.waitUntil(still_running, timeout=20_000)
            hold.unlink()
            setup.qtbot.waitUntil(lambda: not still_running(), timeout=30_000)
    finally:
        hold.unlink(missing_ok=True)
    assert _title_and_date(path) == ("Synthetic Verified Title", _FILE_DATE)


def test_two_windows_confirming_one_apply_receive_one_receipt_and_one_refusal(
    setup: OwnerSetup, confirmed: list[WriteConfirmationSpec], monkeypatch: pytest.MonkeyPatch
) -> None:
    from threading import Barrier

    path = setup.seeded.source_path
    original = path.read_bytes()
    setup.operation("review.approve", path=str(path), candidate_id=setup.seeded.candidate_id)
    submit = DesktopServer._submit_review_request
    main_thread = QThread.currentThread()
    ready = Barrier(2, timeout=25)
    confirmations: list[str] = []
    requests: list[str] = []

    def together(
        writer: DesktopServer, operation: str, arguments: dict[str, Any], *args: Any
    ) -> dict[str, Any]:
        assert QThread.currentThread() != main_thread
        assert operation == "review.apply.execute"
        confirmations.append(arguments["confirmation_id"])
        ready.wait()
        admitted = submit(writer, operation, arguments, *args)
        requests.append(admitted["run_id"])
        return admitted

    with setup.desktop() as first, setup.desktop() as second:
        windows = first, second
        for window in windows:
            setup.select(window)
        monkeypatch.setattr(DesktopServer, "_submit_review_request", together)
        for window in windows:
            window.review_apply_controller.apply_selected_file_changes()

        def settled() -> bool:
            return len(confirmed) == 2 and not any(
                w.review_apply_controller.busy() for w in windows
            )

        setup.qtbot.waitUntil(settled, timeout=45_000)
        assert len(confirmed) == 2
        assert len(confirmations) == 2 and len(set(confirmations)) == 1
        assert len(set(requests)) == 2
        runs = [
            setup.client.request("GET", f"/v1/operations/runs/{run_id}").document()
            for run_id in requests
        ]
        (winner,) = [run for run in runs if run["status"] == "completed"]
        (loser,) = [run for run in runs if run["status"] != "completed"]
        assert loser["error"]["message"] == "This confirmation was already used."
        assert any("This confirmation was already used." in _visible_status(w) for w in windows)
        assert not setup.desktop_writes
        commits = [
            event.operation_id
            for event in FileTransactionEventStore(setup.sessions).list_recent(limit=20)
            if event.event_type == "COMMITTED"
        ]
        assert commits == [winner["result"]["operation_id"]]
        assert path.read_bytes() != original
    setup.operation("review.undo", operation_id=commits[0])
    assert path.read_bytes() == original


def test_a_preview_from_an_old_acquisition_cannot_start_a_review_run(setup: OwnerSetup) -> None:
    from uuid import uuid4

    from beatneat.automation.desktop_server import DESKTOP_WRITER_HEADER

    path = setup.seeded.source_path
    candidate = setup.seeded.candidate_id
    before = path.read_bytes()
    setup.operation("review.approve", path=str(path), candidate_id=candidate)
    preview = setup.operation("review.apply.preview", path=str(path), candidate_id=candidate)
    status = setup.client.request("GET", "/v1/status/busy").document()
    stale = status["desktop_review_acquisition"] - 1
    client = Loopback(
        setup.client.port,
        {
            **setup.client.headers,
            DESKTOP_VERSION_HEADER: status["application_version"],
            DESKTOP_WRITER_HEADER: status["desktop_writer_binding"],
        },
    )
    original_events = FileTransactionEventStore(setup.sessions).list_recent(limit=20)
    request = f"/v1/desktop/review/requests/{uuid4().hex}"
    reply = client.request(
        "POST",
        request,
        {
            "operation": "review.apply.execute",
            "writer_acquisition": stale,
            "arguments": {
                "path": str(path),
                "candidate_id": candidate,
                "confirmation_id": preview["confirmation_id"],
            },
        },
    )
    assert reply.status == 409
    assert "writer changed" in reply.text
    assert client.request("GET", request).document() == {"request_state": "never_arrived"}
    assert FileTransactionEventStore(setup.sessions).list_recent(limit=20) == original_events
    assert path.read_bytes() == before


@pytest.mark.parametrize("library", [{"second": True, "timing_audio": True}], indirect=True)
@pytest.mark.parametrize("local", [True, False], ids=["local", "server"])
def test_apply_confirmation_to_first_file_write(
    library: OwnerSetup, monkeypatch: pytest.MonkeyPatch, local: bool
) -> None:
    from contextlib import nullcontext

    assert library.second is not None
    selected = [(library.seeded.source_path, library.seeded.candidate_id), library.second]
    confirmed_at: list[float] = []

    def confirm(_parent: MainWindow, _spec: WriteConfirmationSpec, **_options: object) -> bool:
        confirmed_at.append(time.perf_counter())
        return True

    monkeypatch.setattr(review_apply_controller, "confirm_write", confirm)
    monkeypatch.setattr(server_review_apply, "confirm_write", confirm)
    timings = []
    server = nullcontext() if local else automation_server(library)
    with server, library.desktop(local=local, durable_sql=True) as window:
        with window._session_factory() as session:
            assert session.connection().exec_driver_sql("PRAGMA synchronous").scalar() == 2
        library.select(window)
        if local:
            window.review_page.approve_button.click()
            _wait_for_approval(library, window)
        else:
            path, candidate = selected[0]
            library.operation("review.approve", path=str(path), candidate_id=candidate)
            window.review_queue_controller.reload_review_queue()
        for path, _candidate in selected:
            old = path.read_bytes()
            modified_before = path.stat().st_mtime_ns
            previous = len(confirmed_at)
            _select(window, (_row_of(window, path),))
            library.qtbot.waitUntil(
                lambda wanted=path: window.review_selection.review_path == wanted,
                timeout=10_000,
            )

            def started_writing(
                wanted: Path = path, prior: int = previous, original_mtime: int = modified_before
            ) -> bool:
                if len(confirmed_at) <= prior:
                    return False
                try:
                    return wanted.stat().st_mtime_ns != original_mtime
                except OSError:
                    # The writer may still be replacing the song on Windows.
                    return False

            window.review_apply_controller.apply_selected_file_changes()
            library.qtbot.waitUntil(started_writing, timeout=35_000)
            timings.append(time.perf_counter() - confirmed_at[-1])
            library.qtbot.waitUntil(
                lambda: not window.review_apply_controller.busy(), timeout=30_000
            )
            # Timestamp the first change above, but let the writer close its handles before
            # verifying the final bytes on Windows.
            assert path.read_bytes() != old
    print(
        json.dumps({"route": "desktop" if local else "server", "confirm_to_file_seconds": timings})
    )
