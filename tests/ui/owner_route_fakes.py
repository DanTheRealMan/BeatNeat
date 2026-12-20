"""Transport-level Plex and exact file faults for the cross-process owner scenarios."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import pytest
from tests.unit.automation.test_v0745_plex_playlist_carry import Mapper
from tests.unit.automation.test_v0798a_duplicate_user_data import UserDataPlex

from beatneat.application.apply_failure_text import SOURCE_CHANGED
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
)
from beatneat.application.plex_integration import PlexClient
from beatneat.audio.fingerprint import (
    ChromaprintAdapter,
    FingerprintAvailability,
    FingerprintResult,
    FingerprintToolMissing,
)
from beatneat.automation.service import AutomationService


def install_recording_check(root: Path, patch: pytest.MonkeyPatch) -> None:
    """Give the desktop and its child writer the same synthetic sound or missing tool."""
    payload = (root / "test-fpcalc").read_text(encoding="ascii")
    ready = FingerprintAvailability(bool(payload), "fpcalc" if payload else None, "test")

    def compare(_self: ChromaprintAdapter, path: Path) -> FingerprintResult:
        assert path.parent == root / "media"
        (root / "compared").write_text(path.name, encoding="utf-8")
        if not payload:
            raise FingerprintToolMissing("fpcalc missing")
        return FingerprintResult(payload, 52.0)

    patch.setattr(ChromaprintAdapter, "availability", lambda _self: ready)
    patch.setattr(ChromaprintAdapter, "fingerprint", compare)


class ScenarioPlex(UserDataPlex):
    def __init__(self, sandbox: Path, paths: list[Path]) -> None:
        super().__init__()
        self.sandbox = sandbox
        self.mapper = Mapper(sandbox / "media")
        self.lock = threading.RLock()
        self.add_track("90", "/music/Before the track.mp3")
        self.add_track("92", "/music/After the track.mp3")
        for index, path in enumerate(paths, start=101):
            self.add_track(str(index), self.mapper.to_plex(path))
        self.set_user("101", userRating=8.0, viewCount=5, lastViewedAt=1792537644)
        self.add_playlist("7", "Lantern Festival", ["90", "101", "92"])
        self.publish()

    def publish(self) -> None:
        data = {
            "playlist": self.keys("7"),
            "paths": {key: row["path"] for key, row in self.tracks.items()},
            "ratings": {key: row.get("userRating") for key, row in self.user.items()},
            "plays": {key: row.get("viewCount") for key, row in self.user.items()},
            "writes": self.writes(),
        }
        staging = self.sandbox / "fake-plex-state.tmp"
        staging.write_text(json.dumps(data), encoding="utf-8")
        staging.replace(self.sandbox / "fake-plex-state.json")

    def index_move(self, source: Path, target: Path) -> None:
        if source == target:
            return
        with self.lock:
            old_path = self.mapper.to_plex(source)
            key = next((key for key, row in self.tracks.items() if row["path"] == old_path), None)
            if key is None:
                return
            self.purge(key)
            successor = "201" if key == "101" else str(int(key) + 100)
            self.add_track(successor, self.mapper.to_plex(target))
            self.publish()

    def __call__(self, method: str, url: str, headers: Any, timeout: float, limit: int) -> bytes:
        path = unquote(urlsplit(url).path)
        hold = self.sandbox / "hold-plex"
        entered = self.sandbox / "plex-entered"
        if path.startswith("/library/") and hold.is_file():
            try:
                with entered.open("x"):
                    pass
            except FileExistsError:
                pass
            else:
                deadline = time.monotonic() + 45
                while hold.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                if hold.exists():
                    raise TimeoutError("The owner scenario did not release fake Plex.")
        with self.lock:
            if path == "/library/sections" and method == "GET":
                self.requests.append((method, path))
                return (
                    b'{"MediaContainer":{"Directory":[{"key":"1","title":"Music",'
                    b'"type":"artist","Location":[{"path":"/music"}]}]}}'
                )
            if path == "/activities" or path.endswith("/refresh"):
                self.requests.append((method, path))
                self.publish()
                return b'{"MediaContainer":{}}'
            result = super().__call__(method, url, headers, timeout, limit)
            self.publish()
            return result


def install(root: Path, specification: Path) -> None:
    settings = json.loads(specification.read_text(encoding="utf-8"))
    tracks = [Path(source) for source in settings["paths"]]
    music = root / "media"
    assert tracks and all(path.resolve().is_relative_to(music.resolve()) for path in tracks)
    plex = ScenarioPlex(root, tracks)
    client = PlexClient("http://127.0.0.1:1", transport=plex)

    def configured(service: AutomationService, **_kwargs: Any) -> tuple[Any, PlexClient, Mapper]:
        assert service.paths.data_dir.resolve().is_relative_to(root.resolve())
        return service._settings(), client, plex.mapper

    def fake_client(service: AutomationService, *_args: object, **_kwargs: object) -> PlexClient:
        assert service.paths.data_dir.resolve().is_relative_to(root.resolve())
        return client

    AutomationService._configured_plex = configured
    AutomationService._plex_client = fake_client

    if settings.get("refuse_second"):
        original = MetadataMutationExecutor.apply

        def refuse_second(executor: MetadataMutationExecutor, **kwargs: Any) -> Any:
            manifest = kwargs["manifest"]
            if manifest.source.path == tracks[1]:
                (root / "second-member-refused").touch(exist_ok=False)
                raise MetadataMutationError("The synthetic source changed.", kind=SOURCE_CHANGED)
            receipt = original(executor, **kwargs)
            plex.index_move(receipt.source_path, receipt.target_path)
            return receipt

        original_undo = MetadataMutationExecutor.undo

        def undo(executor: MetadataMutationExecutor, receipt: Any, **kwargs: Any) -> Any:
            restored = original_undo(executor, receipt, **kwargs)
            plex.index_move(receipt.target_path, receipt.source_path)
            return restored

        MetadataMutationExecutor.apply = refuse_second
        MetadataMutationExecutor.undo = undo
