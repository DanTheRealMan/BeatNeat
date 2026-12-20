"""Resumable installer transfers use only invented data and fake endpoints."""

import os
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path

import pytest
from tests.installer_fixtures import make_session

from beatneat.audio.essentia_signal import ModelAsset
from beatneat.installer.environment import InstallerEnvironment
from beatneat.providers.http import HttpRequest, HttpResponse, ProviderHttpError

PAYLOAD = b"abcdefgh"
ASSET = ModelAsset(
    "model.bin", len(PAYLOAD), sha256(PAYLOAD).hexdigest(), "https://models.example.org/model.bin"
)
ETAG = '"sample"'


class FakeTransfer:
    def __init__(
        self,
        status: int,
        headers: dict[str, str],
        data: bytes,
        *,
        stop: bool = False,
    ) -> None:
        self.status = status
        self.headers = headers
        self.data = data
        self.stop = stop
        self.requests: list[HttpRequest] = []
        self.writes = 0

    def download(
        self,
        request: HttpRequest,
        write_chunk: Callable[[bytes], object],
        *,
        check_response: Callable[[int, dict[str, str]], None],
    ) -> HttpResponse:
        self.requests.append(request)
        if self.status in {200, 206}:
            check_response(self.status, self.headers)
            write_chunk(self.data)
            self.writes += 1
        if self.stop:
            raise ProviderHttpError(
                "Cancelled", status=None, retryable=False, failure_kind="cancelled"
            )
        return HttpResponse(
            self.status, self.headers, b"", "https://cdn.example.org/model?fixture=yes"
        )


def _interrupt(root: Path, *, etag: str = ETAG) -> None:
    from beatneat.installer.pinned_download import acquire_asset, download_store

    start = FakeTransfer(200, {"etag": etag}, PAYLOAD[:4], stop=True)
    with (
        download_store(root, [ASSET]) as store,
        pytest.raises(ProviderHttpError, match="Cancelled"),
    ):
        acquire_asset(store, ASSET, start)


def test_continue_rechecks_prefix_and_ignores_uncommitted_tail(tmp_path: Path) -> None:
    from beatneat.installer.pinned_download import acquire_asset, download_store

    root = tmp_path / "downloads"
    _interrupt(root)
    before = next(root.rglob("*.part"))
    with before.open("ab") as file:
        file.write(b"uncommitted")
    metadata = next(root.rglob("*.json")).read_text(encoding="utf-8")
    assert "?" not in metadata and "token" not in metadata.casefold()
    assert "cdn.example.org" not in metadata
    resume = FakeTransfer(206, {"etag": ETAG, "content-range": "bytes 4-7/8"}, PAYLOAD[4:])
    with download_store(root, [ASSET]) as store:
        result = acquire_asset(store, ASSET, resume)
        assert result.read_bytes() == PAYLOAD
    assert resume.requests[0].url == ASSET.url
    assert resume.requests[0].headers["Range"] == "bytes=4-"
    assert resume.requests[0].headers["If-Range"] == ETAG
    assert resume.requests[0].headers["Accept-Encoding"] == "identity"


@pytest.mark.parametrize("replacement", [b"bad!", b"ab"])
def test_corrupt_or_short_prefix_restarts_from_zero(tmp_path: Path, replacement: bytes) -> None:
    from beatneat.installer.pinned_download import acquire_asset, download_store

    root = tmp_path / "downloads"
    _interrupt(root)
    next(root.rglob("*.part")).write_bytes(replacement)
    restart = FakeTransfer(200, {"etag": ETAG, "content-length": "8"}, PAYLOAD)
    with download_store(root, [ASSET]) as store:
        assert acquire_asset(store, ASSET, restart).read_bytes() == PAYLOAD
    assert "Range" not in restart.requests[0].headers


@pytest.mark.parametrize(
    "headers",
    [
        {"content-range": "bytes 3-7/8"},
        {"content-range": "bytes 4-6/8"},
        {"content-range": "bytes 4-7/9"},
        {"content-range": "bytes 4-7/8", "content-length": "5"},
        {"content-range": "bytes 4-7/8", "content-encoding": "gzip"},
        {"content-range": "bytes 4-7/8", "content-type": "multipart/byteranges; boundary=sample"},
    ],
)
def test_bad_range_headers_leave_the_saved_prefix_intact(
    tmp_path: Path, headers: dict[str, str]
) -> None:
    from beatneat.installer.pinned_download import DownloadError, acquire_asset, download_store

    root = tmp_path / "downloads"
    _interrupt(root)
    before = next(root.rglob("*.part"))
    checkpoint = next(root.rglob("*.json")).read_bytes()
    bad = FakeTransfer(206, {"etag": ETAG, **headers}, PAYLOAD[4:])
    with download_store(root, [ASSET]) as store, pytest.raises(DownloadError):
        acquire_asset(store, ASSET, bad)
    assert bad.writes == 0
    assert before.read_bytes() == PAYLOAD[:4]
    assert next(root.rglob("*.json")).read_bytes() == checkpoint


def test_full_response_restarts_in_a_different_file(tmp_path: Path) -> None:
    from beatneat.installer.pinned_download import acquire_asset, download_store

    root = tmp_path / "downloads"
    _interrupt(root)
    old = next(root.rglob("*.part"))
    full = FakeTransfer(200, {"etag": '"new"'}, PAYLOAD)
    with download_store(root, [ASSET]) as store:
        complete = acquire_asset(store, ASSET, full)
        assert complete != old
        assert complete.read_bytes() == PAYLOAD
    assert full.requests[0].headers["Range"] == "bytes=4-"


@pytest.mark.parametrize("etag", ["", 'W/"sample"', '"bad?value"', '"some-token"'])
def test_unsafe_or_weak_validator_is_never_saved(tmp_path: Path, etag: str) -> None:
    root = tmp_path / "downloads"
    _interrupt(root, etag=etag)
    assert not list(root.rglob("*.json"))


def test_one_writer_owns_an_install_download_store(tmp_path: Path) -> None:
    from beatneat.installer.pinned_download import DownloadError, download_store

    with (
        download_store(tmp_path / "downloads", [ASSET]),
        pytest.raises(DownloadError, match="already"),
        download_store(tmp_path / "downloads", [ASSET]),
    ):
        pytest.fail("A second writer acquired the store")


def test_staging_refuses_a_hardlinked_prefix(tmp_path: Path) -> None:
    from beatneat.installer.pinned_download import DownloadError, acquire_asset, download_store

    root = tmp_path / "downloads"
    _interrupt(root)
    before = next(root.rglob("*.part"))
    other = tmp_path / "unrelated"
    other.hardlink_to(before)
    full = FakeTransfer(200, {"etag": ETAG}, PAYLOAD)
    with pytest.raises(DownloadError, match="regular"), download_store(root, [ASSET]) as store:
        acquire_asset(store, ASSET, full)
    assert not full.requests
    assert other.read_bytes() == PAYLOAD[:4]


def test_discard_only_removes_staging_in_the_exact_preview(tmp_path: Path) -> None:
    from beatneat.installer.pinned_download import (
        discard_saved_download,
        inspect_saved_download,
    )

    root = tmp_path / "downloads"
    _interrupt(root)
    unrelated = root / "other-files"
    unrelated.mkdir()
    (unrelated / "keep").write_bytes(b"not a checkpoint")
    preview = inspect_saved_download(root, [ASSET])
    assert preview.saved == 4
    assert preview.total == 8
    assert preview.staged > preview.saved
    assert discard_saved_download(root, [ASSET], preview) == preview.staged
    assert inspect_saved_download(root, [ASSET]).saved == 0
    assert (unrelated / "keep").read_bytes() == b"not a checkpoint"


def test_retention_expires_a_valid_plan_at_the_exact_age_boundary(
    tmp_path: Path, monkeypatch
) -> None:
    from beatneat.installer import pinned_download

    root = tmp_path / "downloads"
    original_time = 2_000_000_000
    monkeypatch.setattr(pinned_download.time, "time", lambda: original_time)
    _interrupt(root)
    for file in root.rglob("*"):
        if file.is_file():
            os.utime(file, (original_time, original_time))
    expiry = original_time + 86400
    before = pinned_download.inspect_saved_download(root, [ASSET], retention_days=1, now=expiry - 1)
    assert before.saved == 4
    after = pinned_download.inspect_saved_download(root, [ASSET], retention_days=1, now=expiry)
    assert after.staged == 0
    assert not list(root.rglob("*.part"))


def test_discard_refuses_a_changed_preview(tmp_path: Path) -> None:
    from beatneat.installer.pinned_download import (
        DownloadError,
        discard_saved_download,
        inspect_saved_download,
    )

    root = tmp_path / "downloads"
    _interrupt(root)
    preview = inspect_saved_download(root, [ASSET])
    part = next(root.rglob("*.part"))
    with part.open("ab") as incoming:
        incoming.write(b"new")
    with pytest.raises(DownloadError, match="changed"):
        discard_saved_download(root, [ASSET], preview)
    assert part.read_bytes() == PAYLOAD[:4] + b"new"


def test_addons_can_discard_a_saved_download_after_failed_first_setup(
    make_env: Callable[[], InstallerEnvironment], monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.installer import flows

    session = make_session(make_env())
    root = session.layout.model_downloads
    root.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(flows, "mood_assets", lambda: (ASSET,))
    _interrupt(root)
    unrelated = root / "keep"
    unrelated.write_bytes(b"unrelated")

    assert flows.run_modify(session, discard_saved_download=True) == flows.EXIT_OK
    assert not list(root.rglob("*.part"))
    assert unrelated.read_bytes() == b"unrelated"
    assert not session.layout.pointer_path.exists()
    assert not session.env.locations.database_path.exists()


@pytest.mark.parametrize("unconfirmed", [{}, {"etag": 'W/"sample"'}, {"etag": '"different"'}])
def test_changed_validator_retries_the_immutable_source_without_a_range(
    tmp_path: Path, unconfirmed: dict[str, str]
) -> None:
    from beatneat.installer.pinned_download import acquire_asset, download_store

    root = tmp_path / "downloads"
    _interrupt(root)
    stale = FakeTransfer(206, {"content-range": "bytes 4-7/8", **unconfirmed}, PAYLOAD[4:])
    full = FakeTransfer(200, {"etag": '"replacement"'}, PAYLOAD)

    class Transfer:
        def download(self, request, write_chunk, *, check_response):
            handler = stale if not stale.requests else full
            return handler.download(request, write_chunk, check_response=check_response)

    with download_store(root, [ASSET]) as store:
        assert acquire_asset(store, ASSET, Transfer()).read_bytes() == PAYLOAD
    assert stale.requests[0].headers["Range"] == "bytes=4-"
    assert stale.writes == 0
    assert "Range" not in full.requests[0].headers
    assert full.requests[0].url == ASSET.url


def test_expired_redirect_and_unsatisfied_range_leave_the_prefix(tmp_path: Path) -> None:
    from beatneat.installer.pinned_download import DownloadError, acquire_asset, download_store

    root = tmp_path / "downloads"
    _interrupt(root)
    for status in (403, 416):
        transfer = FakeTransfer(status, {}, b"")
        with (
            download_store(root, [ASSET]) as store,
            pytest.raises(DownloadError, match=str(status)),
        ):
            acquire_asset(store, ASSET, transfer)
        assert transfer.writes == 0
        assert transfer.requests[0].url == ASSET.url
        assert next(root.rglob("*.part")).read_bytes() == PAYLOAD[:4]


def test_setup_reads_retention_without_initializing_or_migrating_the_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from contextlib import closing
    from types import SimpleNamespace

    from beatneat.db import sqlite_library
    from beatneat.db.settings_repository import USER_SETTINGS_KEY
    from beatneat.installer import bridge

    path = tmp_path / "synthetic.sqlite3"
    monkeypatch.setattr(bridge, "_paths", lambda: SimpleNamespace(database_path=path))
    assert bridge._download_retention({}) == {"days": 30}
    assert not path.exists()
    with closing(sqlite_library.connect(path)) as connection:
        connection.execute("CREATE TABLE app_settings (key TEXT PRIMARY KEY, value TEXT)")
        connection.execute(
            "INSERT INTO app_settings VALUES (?, ?)",
            (USER_SETTINGS_KEY, '{"installer_download_retention_days":17}'),
        )
        connection.commit()
    before = path.read_bytes()
    assert bridge._download_retention({}) == {"days": 17}
    assert path.read_bytes() == before
