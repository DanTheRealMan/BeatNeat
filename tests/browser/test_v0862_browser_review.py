"""Review in a browser in real headless browsers (0.8.62, T0913).

Test-only and pinned: Playwright 1.66.0 (``uv sync --frozen --group browser-tests``), whose
Chromium build is 160.0.8195.19 (revision 1259) and whose Firefox is 162.0. No browser is
downloaded into the repository: the tests use Playwright's own installed build of that revision
when it is present, else the installed Microsoft Edge or Google Chrome (``channel``), and Firefox
only when its pinned build is installed; otherwise they skip, saying why. Set
``MP3_CLEANER_PLAYWRIGHT_CHANNEL`` to choose a channel, and ``MP3_CLEANER_PLAYWRIGHT_FIREFOX`` to
start another copy of the pinned Firefox. The builds are looked for where Playwright installs
them (``PLAYWRIGHT_BROWSERS_PATH``, else ``ms-playwright`` in this user's real Local AppData,
which the test session otherwise redirects), and Playwright is pointed there too.

On some Windows installations the pinned Firefox does not start ("side-by-side configuration is
incorrect": ``mozglue.dll`` carries its assembly manifest as resource 2, which Windows does not
find for ``firefox.exe``'s dependency). A ``mozglue.manifest`` beside it holding that manifest
makes it start; the tests then skip with that reason rather than fail.

Every test starts the shipped listener, guard, app and service on a free loopback port over a
synthetic sandbox, signs in through the page, and checks what a browser actually does: the
cookie's attributes and that the page cannot read it, the fragment removed before any request,
the keys, accessible names, hostile library text, the Content Security Policy, anti-framing,
another origin's requests, that every request stays on Review's own origin, and sign-out.
"""

from __future__ import annotations

import asyncio
import ctypes
import http.server
import os
import re
import sys
import threading
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import update

playwright_api = pytest.importorskip("playwright.sync_api")

from beatneat.application.review_rows import REVIEW_FIELD_LABELS  # noqa: E402
from beatneat.application.uat_seed import seed_synthetic_uat  # noqa: E402
from beatneat.automation.browser_review.app import (  # noqa: E402
    BrowserReviewRuntime,
    create_browser_review_app,
)
from beatneat.automation.browser_review.listener import (  # noqa: E402
    bind_review_listener,
    review_server,
)
from beatneat.automation.browser_review.sessions import authentication_generation  # noqa: E402
from beatneat.automation.service import AutomationService  # noqa: E402
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel  # noqa: E402

pytestmark = pytest.mark.allow_loopback
HOSTILE = '<img src=x onerror="window.__owned=1">Hostile & "quoted"'
CHROMIUM_REVISION = "1259"


LOCAL_APP_DATA = uuid.UUID("F1B32785-6FBA-4FCF-9D55-7B8E7F157091")  # FOLDERID_LocalAppData


def _real_local_app_data() -> Path | None:
    """This user's Local AppData from the shell (the session redirects ``LOCALAPPDATA``)."""

    if sys.platform != "win32":
        return None
    folder = (ctypes.c_ubyte * 16).from_buffer_copy(LOCAL_APP_DATA.bytes_le)
    found = ctypes.c_wchar_p()
    shell = ctypes.windll.shell32  # type: ignore[attr-defined]
    if shell.SHGetKnownFolderPath(ctypes.byref(folder), 0, None, ctypes.byref(found)) != 0:
        return None
    try:
        return Path(str(found.value))
    finally:
        ctypes.windll.ole32.CoTaskMemFree(found)  # type: ignore[attr-defined]


def _playwright_browsers() -> Path:
    """Where Playwright installs its browsers for this user."""

    configured = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if configured and configured != "0":
        return Path(configured)
    local = _real_local_app_data()
    if local is not None:
        return local / "ms-playwright"
    return Path.home() / ".cache" / "ms-playwright"


def _channel() -> str | None:
    wanted = os.environ.get("MP3_CLEANER_PLAYWRIGHT_CHANNEL")
    if wanted:
        return wanted
    browsers = _playwright_browsers()
    if (browsers / f"chromium-{CHROMIUM_REVISION}").is_dir():
        return None
    for channel, executable in (
        ("msedge", Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")),
        ("chrome", Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")),
    ):
        if executable.is_file():
            return channel
    pytest.skip("no pinned Chromium build or installed Edge/Chrome to drive")


@dataclass
class Served:
    service: AutomationService
    runtime: BrowserReviewRuntime
    origin: str
    port: int


@pytest.fixture
def served(tmp_path: Path) -> Iterator[Served]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-browser-headless")
    service = AutomationService.open(seeded.app_paths)
    service.update_settings({"browser_review_mode": "decisions"})
    with service.session_factory.begin() as session:
        session.execute(update(InventoryRecordModel).values(title=HOSTILE))
    bound = bind_review_listener(0)
    runtime = BrowserReviewRuntime(
        service, generation=authentication_generation("browser-tests"), bound=bound
    )
    server = review_server(create_browser_review_app(runtime), bound)
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(sockets=list(bound.sockets))), daemon=True
    )
    thread.start()
    address = bound.addresses[0]
    try:
        yield Served(service, runtime, address.origin, address.port)
    finally:
        server.should_exit = True
        thread.join(timeout=20)
        service.close()


FIREFOX_REVISION = "1586"  # Playwright 1.66.0's Firefox 162.0


def _firefox_executable() -> str | None:
    """Another copy of the pinned Firefox to start, when one is named."""

    return os.environ.get("MP3_CLEANER_PLAYWRIGHT_FIREFOX") or None


def _firefox_installed() -> bool:
    if _firefox_executable() is not None:
        return Path(str(_firefox_executable())).is_file()
    return (_playwright_browsers() / f"firefox-{FIREFOX_REVISION}").is_dir()


def _first_line(error: BaseException) -> str:
    lines = [line.strip() for line in str(error).splitlines() if line.strip()]
    return f"{type(error).__name__}: {lines[0] if lines else ''}"


@pytest.fixture(scope="module", params=["chromium", "firefox"])
def browser(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[Any]:
    engine = str(request.param)
    if engine == "firefox" and not _firefox_installed():
        pytest.skip(
            f"Playwright's pinned Firefox (revision {FIREFOX_REVISION}) is not installed: "
            "uv run --group browser-tests playwright install firefox"
        )
    channel = _channel() if engine == "chromium" else None
    executable = _firefox_executable() if engine == "firefox" else None
    with pytest.MonkeyPatch.context() as patch:
        # Playwright's driver looks for its builds under LOCALAPPDATA, which the session redirects.
        patch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(_playwright_browsers()))
        # 0.8.62: and keeps its profiles and artifacts in a folder pytest owns. A browser that
        # could not start left them in the session's temp folder, which then failed the session
        # ("Pytest left unowned temporary directories", the 0.8.62 matrix's unit shard).
        driver_temp = str(tmp_path_factory.mktemp(f"playwright-{engine}"))
        for name in ("TMP", "TEMP", "TMPDIR"):
            patch.setenv(name, driver_temp)
        with playwright_api.sync_playwright() as playwright:
            try:
                launcher = playwright.chromium if engine == "chromium" else playwright.firefox
                launched = launcher.launch(
                    headless=True, channel=channel, executable_path=executable
                )
            except Exception as error:  # pragma: no cover - depends on the machine
                pytest.skip(f"the {engine} browser could not start: {_first_line(error)}")
            try:
                yield launched
            finally:
                launched.close()


def _sign_in(browser: Any, served: Served, family: str = "ipv4") -> tuple[Any, Any, list[str]]:
    context = browser.new_context()
    page = context.new_page()
    requested: list[str] = []
    page.on("request", lambda request: requested.append(request.url))
    launch = served.runtime.launch(family)
    page.goto(launch["url"])
    page.get_by_role("button", name="Open Review").click()
    page.get_by_role("tab", name=re.compile("To decide")).wait_for()
    page.locator("#queue-rows tr").first.wait_for()
    return context, page, requested


def test_sign_in_sets_a_cookie_the_page_cannot_read_and_drops_the_fragment(
    browser: Any, served: Served
) -> None:
    context, page, requested = _sign_in(browser, served)
    try:
        assert "#" not in page.url
        assert not any("launch=" in url for url in requested)
        cookies = {cookie["name"]: cookie for cookie in context.cookies()}
        session = cookies["mp3c_review"]
        assert session["httpOnly"] is True
        assert session["sameSite"] == "Strict"
        assert session["path"] == "/review"
        assert session["secure"] is True
        assert page.evaluate("document.cookie") == ""
        # Every request stayed on Review's own origin.
        assert requested and all(url.startswith(served.origin + "/") for url in requested)
    finally:
        context.close()


def test_hostile_library_text_is_shown_as_text(browser: Any, served: Served) -> None:
    context, page, _requested = _sign_in(browser, served)
    try:
        page.locator("#queue-rows tr").first.click()
        page.locator("#detail-fields").wait_for()
        assert page.evaluate("window.__owned") is None
        assert page.locator("#queue-rows img").count() == 0
        assert HOSTILE in page.locator("#detail-fields").inner_text()
    finally:
        context.close()


def test_keep_uses_field_names_with_identical_captions(
    browser: Any, served: Served, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in REVIEW_FIELD_LABELS:
        monkeypatch.setitem(REVIEW_FIELD_LABELS, name, "Glimble")
    context, page, _requested = _sign_in(browser, served)
    try:
        page.locator("#queue-rows tr").first.click()
        page.locator("#inspector-body").wait_for(timeout=5000)
        title = page.locator("#detail-fields tr").filter(has_text=HOSTILE)
        assert title.locator("th").inner_text() == "Glimble"
        assert title.locator("input").count() == 1
        title.locator("input").check()
        with page.expect_response("**/review/api/decide") as answer:
            page.locator("[data-action='approve']").click()
        assert answer.value.request.post_data_json["keep"] == ["title"]
        assert answer.value.ok
    finally:
        context.close()


def test_album_artist_follows_policy_and_manual_keeps_under_another_caption(
    browser: Any, served: Served, monkeypatch: pytest.MonkeyPatch
) -> None:
    served.service.update_settings({"field_policy_artist": "never_change"})
    with served.service.session_factory.begin() as session:
        session.execute(
            update(InventoryRecordModel).values(
                artist="Copper Lines", album_artist="Various Artists", album="Harbor Songs"
            )
        )
        session.execute(
            update(IdentificationCandidateModel).values(
                artist="The Glass Harbor", album_artist=None, album="The Glass Harbor LP"
            )
        )
    served.runtime.model.revision.bump()
    for name in ("album", "artist", "album_artist"):
        monkeypatch.setitem(REVIEW_FIELD_LABELS, name, "Glimble")
    context, page, _requested = _sign_in(browser, served)
    try:
        page.locator("#queue-rows tr").first.click()
        page.locator("#inspector-body").wait_for(timeout=5000)
        album_artist = page.locator("#detail-fields tr").filter(has_text="Various Artists")
        assert album_artist.locator("th").inner_text() == "Glimble"
        proposed = album_artist.locator("td").nth(1)
        assert "Copper Lines" in proposed.inner_text()
        assert page.locator("input[data-keep='artist']").count() == 0
        album = page.locator("input[data-keep='album']")
        album.check()
        assert "Various Artists" in proposed.inner_text()
        album.uncheck()
        assert "Copper Lines" in proposed.inner_text()
    finally:
        context.close()


@pytest.mark.parametrize("invalid", [None, "constructor", "artist"])
def test_detail_with_missing_unknown_or_duplicate_names_refuses_decisions(
    browser: Any, served: Served, monkeypatch: pytest.MonkeyPatch, invalid: str | None
) -> None:
    original = served.runtime.detail

    def malformed(*args: Any, **kwargs: Any) -> dict[str, Any]:
        detail = original(*args, **kwargs)
        if invalid is None:
            detail["fields"][0].pop("name", None)
        else:
            detail["fields"][0]["name"] = invalid
        return detail

    monkeypatch.setattr(served.runtime, "detail", malformed)
    context, page, requested = _sign_in(browser, served)
    try:
        page.locator("#queue-rows tr").first.click()
        page.get_by_text("Refresh Review to see the current fields.").wait_for(timeout=5000)
        assert page.locator("#inspector-body").is_hidden()
        page.keyboard.press("a")
        assert not any(url.endswith("/review/api/decide") for url in requested)
    finally:
        context.close()


def test_keys_names_and_decisions(browser: Any, served: Served) -> None:
    context, page, _requested = _sign_in(browser, served)
    try:
        row = page.locator("#queue-rows tr").first
        row.click()
        page.locator("#inspector-body").wait_for()
        for name in ("Approve", "Keep as is", "Skip", "Undo decision", "Previous", "Next"):
            assert page.get_by_role("button", name=re.compile(name)).count() >= 1, name
        page.get_by_role("button", name=re.compile("^Approve")).first.wait_for()
        # Typing in the search box never decides.
        page.locator("#search").focus()
        page.keyboard.press("a")
        assert page.locator("#search").input_value() == "a"
        page.locator("#search").fill("")
        row.click()
        ref = row.get_attribute("data-ref") or ""
        page.keyboard.press("a")
        # Approved: announced, and the row leaves To decide (the update feed redraws the page).
        page.wait_for_function(
            """ref => document.getElementById("live").textContent.includes("Approved")
                || !document.querySelector('#queue-rows tr[data-ref="' + ref + '"]')""",
            arg=ref,
            timeout=10_000,
        )
        item = served.runtime.model.item(served.runtime.refs.row_id(ref))
        assert item is not None and item.review_state == "approved"
        sizes = page.evaluate(
            "Array.from(document.querySelectorAll('button:not([hidden]), input')).filter("
            "e => e.offsetParent).map(e => [e.getBoundingClientRect().width,"
            " e.getBoundingClientRect().height])"
        )
        assert all(width >= 18 and height >= 18 for width, height in sizes)
    finally:
        context.close()


def test_the_content_security_policy_blocks_injected_script(browser: Any, served: Served) -> None:
    context, page, _requested = _sign_in(browser, served)
    try:
        violations = page.evaluate(
            """() => new Promise(resolve => {
                document.addEventListener('securitypolicyviolation', event =>
                    resolve(event.violatedDirective), {once: true});
                const script = document.createElement('script');
                script.textContent = 'window.__inline = 1';
                document.body.appendChild(script);
                setTimeout(() => resolve(null), 2000);
            })"""
        )
        assert violations is not None and violations.startswith("script-src")
        assert page.evaluate("window.__inline") is None
    finally:
        context.close()


class _Other(http.server.BaseHTTPRequestHandler):
    """Another local origin that tries to frame Review and to call its API."""

    target = ""

    def do_GET(self) -> None:
        body = (
            "<!doctype html><title>other</title>"
            f'<iframe id="frame" src="{self.target}/review"></iframe>'
            "<script>window.__result = fetch("
            f'"{self.target}/review/api/session", {{credentials: "include"}})'
            ".then(r => 'answered ' + r.status).catch(() => 'blocked');</script>"
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        return


def test_another_origin_can_neither_frame_nor_read_review(browser: Any, served: Served) -> None:
    _Other.target = served.origin
    other = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Other)
    worker = threading.Thread(target=other.serve_forever, daemon=True)
    worker.start()
    context, _page, _requested = _sign_in(browser, served)
    try:
        attacker = context.new_page()
        attacker.goto(f"http://127.0.0.1:{other.server_address[1]}/")
        result = attacker.evaluate("window.__result")
        assert result == "blocked"
        # Review never renders inside another origin's frame (frame-ancestors 'none'). The
        # blocked frame shows the browser's error page, whose content Firefox never exposes (a
        # count inside it waits forever), so wait a bounded time for Review's sign-in instead:
        # it renders well within it when it is allowed to.
        frame = attacker.frame_locator("#frame")
        with pytest.raises(playwright_api.TimeoutError):
            frame.locator("#signin").wait_for(state="attached", timeout=2_000)
    finally:
        context.close()
        other.shutdown()


def test_sign_out_ends_the_session(browser: Any, served: Served) -> None:
    context, page, _requested = _sign_in(browser, served)
    try:
        page.get_by_role("button", name="Sign out").click()
        page.locator("#signin-message").filter(has_text="signed out").wait_for()
        page.reload()
        page.locator("#signin-message").filter(has_text="Open Review").wait_for()
        assert served.runtime.store.summary()["sessions"] == 0
    finally:
        context.close()


def test_a_new_tab_replaces_the_old_one_without_signing_it_out(
    browser: Any, served: Served
) -> None:
    """0.8.62 hardening (T0976): two tabs of one browser share its cookie but not their proofs.
    The old tab's refused request must leave the cookie the new tab was given."""

    context, first, _requested = _sign_in(browser, served)
    try:
        second = context.new_page()
        second.goto(served.runtime.launch("ipv4")["url"])
        second.get_by_role("button", name="Open Review").click()
        second.locator("#queue-rows tr").first.wait_for()

        def cookie() -> str:
            return str(next(c["value"] for c in context.cookies() if c["name"] == "mp3c_review"))

        given = cookie()
        # The old tab's update stream ends; it asks why with the browser's cookie (now the new
        # tab's) and its own proof, is refused, and says so.
        first.locator("#signin-message").filter(has_text="opened in another tab").wait_for(
            timeout=10_000
        )
        assert cookie() == given
        status = second.evaluate(
            """fetch("/review/api/session", {headers: {"X-Review-Proof":
                sessionStorage.getItem("mp3c.review.proof")}}).then(r => r.status)"""
        )
        assert status == 200
        assert served.runtime.store.summary()["sessions"] == 1
    finally:
        context.close()


def test_a_decision_in_another_window_shows_within_a_poll(browser: Any, served: Served) -> None:
    context, page, _requested = _sign_in(browser, served)
    try:
        ref = page.locator("#queue-rows tr").first.get_attribute("data-ref") or ""
        item = served.runtime.model.item(served.runtime.refs.row_id(ref))
        assert item is not None
        listed = page.locator(f'#queue-rows tr[data-ref="{ref}"]')
        # The desktop (another window) approves: the row leaves To decide within a poll.
        served.service.approve(Path(item.path), item.top_candidate_id)
        listed.wait_for(state="detached", timeout=3_000)
        # It undoes the decision: the row is back.
        served.service.unapprove(Path(item.path))
        listed.wait_for(timeout=3_000)
    finally:
        context.close()


def test_the_ipv6_origin_is_its_own_origin_with_its_own_cookie(
    browser: Any, served: Served
) -> None:
    six = served.runtime.bound.address_of("ipv6")
    if six is None:
        pytest.skip("this computer has no IPv6 loopback")
    context, page, requested = _sign_in(browser, served, "ipv6")
    try:
        assert page.url.startswith("http://[::1]:")
        assert "#" not in page.url
        assert requested and all(url.startswith(six.origin + "/") for url in requested)
        cookies = [cookie for cookie in context.cookies() if cookie["name"] == "mp3c_review"]
        assert len(cookies) == 1
        cookie = cookies[0]
        assert cookie["domain"] in {"[::1]", "::1"}
        assert cookie["httpOnly"] is True and cookie["sameSite"] == "Strict"
        assert cookie["path"] == "/review"
        assert page.evaluate("document.cookie") == ""
        # The IPv4 origin is another origin: its page cannot read the IPv6 one's API, and a
        # request naming the IPv4 Host on the IPv6 socket is refused before any route.
        other = context.new_page()
        other.goto(served.origin + "/review")
        result = other.evaluate(
            f"""fetch("{six.origin}/review/api/session", {{credentials: "include"}})
                .then(r => "answered " + r.status).catch(() => "blocked")"""
        )
        assert result == "blocked"
        status = page.evaluate(
            """fetch("/review/api/session", {headers: {"X-Review-Proof": "x"}})
                .then(r => r.status)"""
        )
        assert status == 401
    finally:
        context.close()


def test_the_ipv6_socket_checks_its_exact_host_and_origin(served: Served) -> None:
    import http.client

    six = served.runtime.bound.address_of("ipv6")
    if six is None:
        pytest.skip("this computer has no IPv6 loopback")

    def status(headers: dict[str, str]) -> int:
        connection = http.client.HTTPConnection("::1", six.port, timeout=10)
        try:
            connection.request("GET", "/review", headers=headers)
            return connection.getresponse().status
        finally:
            connection.close()

    assert status({"Host": six.authority}) == 200
    assert status({"Host": f"127.0.0.1:{six.port}"}) == 421
    assert status({"Host": f"localhost:{six.port}"}) == 421
    assert status({"Host": six.authority, "Origin": served.origin}) == 403
    assert status({"Host": six.authority, "Origin": six.origin}) == 200


def test_browser_apply_has_an_exact_preview_and_separate_confirmation(
    browser: Any, served: Served
) -> None:
    from beatneat.automation.writer_readiness import WriterReadiness
    from beatneat.db.writer_lease import WriterLease

    service = served.service
    with service.session_factory.begin() as db:
        from beatneat.db.settings_repository import UserSettingsRepository

        repo = UserSettingsRepository(db)
        settings = repo.load()
        repo.save(
            settings.model_copy(
                update={
                    "browser_review_apply_enabled": True,
                    "browser_review_apply_verification": "no_check",
                    "path_update_mode": "keep_current",
                    "backup_strategy": "full_file",
                }
            )
        )
    with service.session_factory() as db:
        from sqlalchemy import select

        from beatneat.db.models import IdentificationCandidateModel

        candidate = db.scalars(select(IdentificationCandidateModel)).one()
        row = db.get(InventoryRecordModel, candidate.inventory_record_id)
        assert row is not None
        path, candidate_id = Path(row.path), candidate.id
    service.approve(path, candidate_id)
    before = path.read_bytes()
    lease = WriterLease(service.engine, kind="automation API server", heartbeat_seconds=3600)
    readiness = WriterReadiness(
        recover=lambda: {}, writes_in_flight=lambda: 0, report=lambda _: None
    )
    readiness.attach(lease)
    service.writer_readiness = readiness
    served.runtime._credential = lambda: served.runtime.store.generation
    assert lease.start()
    context = browser.new_context()
    try:
        page = context.new_page()
        paths: list[str] = []
        page.on("request", lambda request: paths.append(request.url))
        launch = served.runtime.launch(desktop_apply=True)
        page.goto(launch["url"])
        page.get_by_role("button", name="Open Review").click()
        page.get_by_role("tab", name=re.compile("Approved")).click()
        page.get_by_role("checkbox", name=re.compile(r"^Select (?!every)")).first.check()
        page.get_by_role("button", name="Preview Apply").first.click()
        dialog = page.get_by_role("dialog", name="Apply 1 approved track")
        dialog.wait_for()
        assert path.name in dialog.inner_text() and str(path) not in dialog.inner_text()
        assert path.read_bytes() == before
        confirm = dialog.get_by_role("button", name="Confirm and apply")
        assert not confirm.is_enabled()
        dialog.get_by_role("button", name="Prepare to confirm").click()
        playwright_api.expect(confirm).to_be_enabled()
        assert path.read_bytes() == before
        confirm.click()
        page.get_by_text("Find this change in desktop Activity.", exact=False).wait_for()
        assert path.read_bytes() != before
        assert not any("/apply/" in url and "?" in url for url in paths)
        after = path.read_bytes()
        page.reload()
        page.get_by_role("tab", name=re.compile("To decide")).wait_for()
        assert path.read_bytes() == after
    finally:
        context.close()
        lease.stop()
