"""Exercise speech setup progress and ownership using small offline model fixtures."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from beatneat.installer import bridge, speech_model
from beatneat.installer.app import AppVersion, BridgeError
from beatneat.installer.environment import InstallerEnvironment
from beatneat.installer.layout import InstallLayout, Manifest
from beatneat.installer.logs import OperationLog
from beatneat.installer.progress import InstallControl
from beatneat.installer.steps import SpeechModel
from beatneat.installer.system import SandboxSystemActions
from beatneat.installer.transaction import Context, Transaction


class FakeTqdm:
    def __init__(self, *, desc: str, unit: str = "", **_options: object) -> None:
        self.desc = desc
        self.unit = unit
        self.n = 0

    def update(self, count: int = 1) -> None:
        self.n += count
        self.display()

    def display(self) -> None:
        pass


def test_speech_bridge_reports_exact_bytes_from_a_private_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "hf-cache"
    cache.mkdir()
    stage = cache / (".mp3c-speech-" + "a" * 32)
    stage.mkdir()
    revision = "c" * 40
    files = {"model.bin": b"synthetic model", "config.json": b"{}"}
    expected_total = sum(map(len, files.values()))
    checked = []
    attempts = []
    ticks = (float(index) for index in range(20))
    monkeypatch.setattr(speech_model, "time", SimpleNamespace(monotonic=ticks.__next__))

    def snapshot(repo: str, **options: object) -> str | list[SimpleNamespace]:
        assert repo == "Example/Whisper-fixture"
        attempts.append(options)
        assert Path(str(options["cache_dir"])).is_relative_to(stage)
        assert Path(str(options["local_dir"])).is_relative_to(stage)
        if options.get("dry_run"):
            return [
                SimpleNamespace(commit_hash=revision, filename=name, file_size=len(data))
                for name, data in files.items()
            ]
        assert options["revision"] == revision
        download = options["tqdm_class"](desc="Reconstructing (incomplete total...)", unit="B")
        assert (
            json.loads((stage / "progress.json").read_text(encoding="utf-8"))["total"]
            == expected_total
        )
        local = Path(str(options["local_dir"]))
        local.mkdir()
        for name, data in files.items():
            (local / name).write_bytes(data)
            download.update(len(data))
            sample = json.loads((stage / "progress.json").read_text(encoding="utf-8"))
            assert sample["done"] == download.n
            checked.append(download.n)
        return str(local)

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=snapshot))
    monkeypatch.setitem(sys.modules, "tqdm", SimpleNamespace(tqdm=FakeTqdm))
    monkeypatch.setitem(
        sys.modules,
        "faster_whisper",
        SimpleNamespace(download_model=lambda _model: pytest.fail("shared-cache download")),
    )
    monkeypatch.setenv("HF_HUB_CACHE", str(cache))
    prepared = bridge._speech_download({"model": "Example/Whisper-fixture", "stage": str(stage)})

    assert prepared["repository"] == "Example/Whisper-fixture"
    assert prepared["revision"] == revision
    assert checked[-1] == expected_total and len(attempts) == 2
    assert (
        json.loads((stage / "progress.json").read_text(encoding="utf-8"))["done"] == expected_total
    )
    assert {item.name for item in (stage / "verified").iterdir()} == set(files)
    assert not (cache / "models--Example--Whisper-fixture").exists()


@pytest.mark.parametrize("stop", [False, True])
def test_speech_setup_reports_bytes_and_stop_cleans_only_its_attempt(
    monkeypatch: pytest.MonkeyPatch,
    sandbox: Path,
    make_env: Callable[..., InstallerEnvironment],
    stop: bool,
) -> None:
    env = make_env()
    control = InstallControl()
    layout = InstallLayout(sandbox / "root")
    layout.journal_dir.mkdir(parents=True)
    ctx = Context(
        env=env,
        layout=layout,
        system=SandboxSystemActions(env),
        log=OperationLog("test"),
        manifest=Manifest(root=str(layout.root), python=""),
        control=control,
    )
    cache = sandbox / "hf-model-cache"
    old_cache = cache / "models--Systran--faster-whisper-small" / "blobs"
    old_cache.mkdir(parents=True)
    unchanged = old_cache / "preexisting.incomplete"
    unchanged.write_bytes(b"belongs to an existing use of the Hub")
    revision = "c" * 40
    observed: list[str] = []

    def fake_bridge(
        _app: AppVersion, command: str, payload: dict[str, Any], **options: Any
    ) -> dict[str, Any]:
        if command == "speech-check":
            return {"model_cached": False, "cache_directory": str(cache)}
        assert command == "speech-download"
        stage = Path(payload["stage"])
        assert options["extra_env"] == {"HF_XET_CACHE": str(stage / "xet")}
        (stage / "new.incomplete").write_bytes(b"belongs to this attempt")
        (stage / "progress.json").write_text(
            json.dumps({"done": 4_096, "total": 8_192, "elapsed": 12}),
            encoding="utf-8",
        )
        assert options["keep_running"]() is True
        observed.append(control.snapshot().detail)
        if stop:
            control.stop()
            assert options["keep_running"]() is False
            raise BridgeError("Setup was stopped by request.")
        verified = stage / "verified"
        verified.mkdir()
        (verified / "model.bin").write_bytes(b"verified model")
        (verified / "config.json").write_bytes(b"{}")
        return {"repository": "Systran/faster-whisper-small", "revision": revision}

    monkeypatch.setattr(AppVersion, "bridge", fake_bridge)
    step = SpeechModel("Fetch the speech model (small)", {"version_id": "v1", "model": "small"})
    result = Transaction(ctx, "install", [step], journal_dir=ctx.layout.journal_dir).run()

    assert len(observed) == 1 and "4,096 of 8,192 bytes (50%)" in observed[0]
    assert "About 12 s remaining" in observed[0]
    assert not list(cache.glob(".mp3c-speech-*"))
    assert unchanged.read_bytes() == b"belongs to an existing use of the Hub"
    target = old_cache.parent / "snapshots" / revision
    if stop:
        assert result.rolled_back and not result.committed
        assert result.error == "Setup was stopped by request."
        assert not target.exists()
    else:
        assert result.committed and not result.rolled_back
        assert (target / "model.bin").read_bytes() == b"verified model"
        assert (target / "config.json").read_bytes() == b"{}"


def test_temporary_progress_contention_does_not_stop_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "progress.json"
    atomic_write = speech_model.atomic_write_text
    writes = 0

    def busy_once(target: Path, payload: str) -> None:
        nonlocal writes
        writes += 1
        if writes == 2:
            raise PermissionError("the installer is briefly reading the previous sample")
        atomic_write(target, payload)

    monkeypatch.setitem(sys.modules, "tqdm", SimpleNamespace(tqdm=FakeTqdm))
    monkeypatch.setattr(speech_model, "atomic_write_text", busy_once)
    ticks = (float(index) for index in range(20))
    monkeypatch.setattr(speech_model, "time", SimpleNamespace(monotonic=ticks.__next__))
    progress, report = speech_model._reporter(path, 10)
    meter = progress(desc="Reconstructing", unit="B")
    meter.update(5)
    assert speech_model.read_progress(tmp_path)[0] == 0
    report(10, force=True)
    assert speech_model.read_progress(tmp_path)[0] == 10


def test_speech_publication_preserves_an_occupied_snapshot(tmp_path: Path) -> None:
    stage = tmp_path / (speech_model.STAGE_PREFIX + "a" * 32)
    verified = stage / speech_model.VERIFIED_FOLDER
    verified.mkdir(parents=True)
    (verified / "config.json").write_bytes(b"{}")
    (verified / "model.bin").write_bytes(b"new model")
    revision = "c" * 40
    destination = tmp_path / "models--Example--Whisper" / "snapshots" / revision
    destination.mkdir(parents=True)
    existing = destination / "model.bin"
    existing.write_bytes(b"existing bytes")

    assert speech_model.publish_model(tmp_path, stage, "Example/Whisper", revision) is False

    assert existing.read_bytes() == b"existing bytes"
    assert (verified / "model.bin").read_bytes() == b"new model"
