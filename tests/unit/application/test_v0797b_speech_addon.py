"""0.7.97 part B: speech recognition as an optional add-on (speech
recognition for untitled clips, an optional add-on enabled per machine).

The pyproject extra ``speech`` installs faster-whisper; these tests never need it: a fake engine
factory stands in for ``faster_whisper.WhisperModel`` and a temporary folder for the Hugging Face
cache (no model in CI, nothing downloaded)."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any, ClassVar

import pytest

from beatneat.application import content_speech
from beatneat.application.content_speech import (
    INSTALL_COMMAND,
    LocalWhisperTranscriber,
    SpeechSettings,
    cached_model_folder,
    downloadable_name,
    speech_status,
    transcriber_for,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings

ROOT = Path(__file__).resolve().parents[3]


def _installed(_name: str) -> object:
    return object()


def _missing(_name: str) -> None:
    return None


def _cache(tmp_path: Path, repository: str = "Systran/faster-whisper-large-v3") -> Path:
    cache = tmp_path / "hub"
    snapshot = cache / ("models--" + repository.replace("/", "--")) / "snapshots" / "abc123"
    snapshot.mkdir(parents=True)
    (snapshot / "model.bin").write_bytes(b"weights")
    return cache


class _Segment:
    def __init__(self, text: str) -> None:
        self.text = text


class _Info:
    language = "en"


class _FakeEngine:
    """Stands in for faster_whisper.WhisperModel: records how it was built and called."""

    built: ClassVar[list[tuple[str, dict[str, Any]]]] = []

    def __init__(self, model: str, **options: Any) -> None:
        type(self).built.append((model, options))
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def transcribe(self, path: str, **options: Any) -> tuple[Any, Any]:
        self.calls.append((path, options))
        return iter([_Segment(" This is WKRP "), _Segment(""), _Segment("in Cincinnati.")]), _Info()


@pytest.fixture(autouse=True)
def _fresh_engine_log() -> None:
    _FakeEngine.built = []


def test_the_extra_pins_faster_whisper_and_the_lock_holds_it() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    requirement, pyav = project["project"]["optional-dependencies"]["speech"]
    assert requirement.startswith("faster-whisper==")
    # faster-whisper 1.2.1 passes PyAV's metadata_errors, which PyAV 19 removed.
    assert pyav == "av>=11,<19"
    lock = (ROOT / "uv.lock").read_text(encoding="utf-8")
    assert 'name = "faster-whisper"' in lock
    assert f'version = "{requirement.split("==")[1]}"' in lock
    # The add-on is optional: nothing in the default dependencies needs it.
    assert not any("whisper" in item for item in project["project"]["dependencies"])


def test_defaults_are_cpu_int8_offline() -> None:
    settings = SpeechSettings.of(UserSettings())
    assert settings == SpeechSettings("large-v3", "cpu", "int8", 0, False)
    assert UserSettings().content_speech_recognition == "off"


def test_a_cached_model_is_loaded_with_the_machine_settings(tmp_path: Path) -> None:
    cache = _cache(tmp_path)
    settings = SpeechSettings("large-v3", "cpu", "int8", 6, False)
    transcriber = LocalWhisperTranscriber(
        settings, cache=cache, find_spec=_missing, loader=_FakeEngine
    )
    availability = transcriber.availability()
    first = transcriber.transcribe(tmp_path / "clip.mp3", max_seconds=12)
    second = transcriber.transcribe(tmp_path / "other.mp3")

    assert availability.available and availability.reason == "ready"
    assert first.text == "This is WKRP in Cincinnati." and first.language == "en"
    assert second.backend == "local_whisper"
    ((model, options),) = _FakeEngine.built  # loaded once, reused
    assert Path(model) == cached_model_folder("large-v3", cache=cache)
    assert options == {
        "device": "cpu",
        "compute_type": "int8",
        "cpu_threads": 6,
        "local_files_only": True,
    }


def test_the_clip_window_vad_and_token_cap_are_passed(tmp_path: Path) -> None:
    engines: list[_FakeEngine] = []

    def loader(model: str, **options: Any) -> _FakeEngine:
        engine = _FakeEngine(model, **options)
        engines.append(engine)
        return engine

    transcriber = LocalWhisperTranscriber(
        SpeechSettings(), cache=_cache(tmp_path), find_spec=_missing, loader=loader
    )
    transcriber.transcribe(tmp_path / "clip.mp3", max_seconds=12)
    ((path, options),) = engines[0].calls
    assert path.endswith("clip.mp3")
    assert options["vad_filter"] is True
    assert options["clip_timestamps"] == [0.0, 12.0]
    assert options["max_new_tokens"] == content_speech.MAX_NEW_TOKENS
    assert options["condition_on_previous_text"] is False


def test_without_the_extra_the_backend_says_how_to_install_it(tmp_path: Path) -> None:
    transcriber = LocalWhisperTranscriber(
        SpeechSettings(), cache=_cache(tmp_path), find_spec=_missing
    )
    availability = transcriber.availability()
    assert not availability.available
    assert INSTALL_COMMAND in availability.reason
    with pytest.raises(RuntimeError, match="extra"):
        transcriber.transcribe(tmp_path / "clip.mp3")


def test_an_uncached_model_is_never_downloaded_unless_allowed(tmp_path: Path) -> None:
    cache = tmp_path / "empty-hub"
    offline = LocalWhisperTranscriber(
        SpeechSettings("medium.en"), cache=cache, find_spec=_installed, loader=_FakeEngine
    )
    assert not offline.availability().available
    assert "nothing is downloaded" in offline.availability().reason
    with pytest.raises(RuntimeError):
        offline.transcribe(tmp_path / "clip.mp3")
    assert _FakeEngine.built == []

    allowed = LocalWhisperTranscriber(
        SpeechSettings("medium.en", allow_download=True),
        cache=cache,
        find_spec=_installed,
        loader=_FakeEngine,
    )
    assert allowed.availability().available
    allowed.transcribe(tmp_path / "clip.mp3")
    ((model, options),) = _FakeEngine.built
    assert model == "medium.en"
    assert options["local_files_only"] is False
    assert options["download_root"] == str(cache)


def test_a_local_folder_is_never_a_download_name(tmp_path: Path) -> None:
    folder = tmp_path / "converted"
    folder.mkdir()
    (folder / "model.bin").write_bytes(b"x")
    assert cached_model_folder(str(folder)) == folder
    assert downloadable_name("large-v3") == "large-v3"
    assert downloadable_name("Systran/faster-whisper-small") == "Systran/faster-whisper-small"
    assert downloadable_name(r"C:\Models\whisper") is None
    assert downloadable_name("./models/x") is None
    assert downloadable_name("a/b/c") is None
    # A repository id is found in the cache under its own name.
    cache = _cache(tmp_path, "distil-whisper/distil-large-v3.5-ct2")
    assert cached_model_folder("distil-whisper/distil-large-v3.5-ct2", cache=cache) is not None


def test_cuda_and_float16_reach_the_engine(tmp_path: Path) -> None:
    transcriber = transcriber_for(
        "local_whisper", SpeechSettings("large-v3", "cuda", "float16", 0, False)
    )
    assert isinstance(transcriber, LocalWhisperTranscriber)
    local = LocalWhisperTranscriber(
        transcriber.settings, cache=_cache(tmp_path), find_spec=_missing, loader=_FakeEngine
    )
    local.transcribe(tmp_path / "clip.mp3")
    assert _FakeEngine.built[0][1]["device"] == "cuda"
    assert _FakeEngine.built[0][1]["compute_type"] == "float16"
    assert transcriber_for("off", SpeechSettings()).availability().backend == "off"


def test_the_status_names_the_next_step(tmp_path: Path) -> None:
    cache = _cache(tmp_path)
    missing = speech_status("off", SpeechSettings(), cache=cache, find_spec=_missing)
    assert missing["installed"] is False and missing["ready"] is False
    assert INSTALL_COMMAND in missing["next_step"]
    assert missing["versions"] == {}

    installed_off = speech_status("off", SpeechSettings(), cache=cache, find_spec=_installed)
    assert installed_off["installed"] is True and installed_off["enabled"] is False
    assert "Speech recognition of untitled clips" in installed_off["next_step"]
    assert installed_off["model"]["cached_folder"] is not None

    ready = speech_status("local_whisper", SpeechSettings(), cache=cache, find_spec=_installed)
    assert ready["ready"] is True and ready["next_step"].startswith("Ready")
    assert ready["settings"]["content_speech_device"] == "cpu"

    uncached = speech_status(
        "local_whisper", SpeechSettings("small"), cache=cache, find_spec=_installed
    )
    assert uncached["ready"] is False
    assert "allow the model download" in uncached["next_step"]


def test_the_status_operation_on_every_interface(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        service.update_settings(
            {
                "content_speech_recognition": "local_whisper",
                "content_speech_device": "auto",
                "content_speech_compute_type": "int8_float16",
                "content_speech_cpu_threads": 8,
                "content_speech_model_download": "never",
            }
        )
        document = service.invoke("library.content_speech.status", {})
    finally:
        service.close()

    assert document["read_only"] is True and document["machine_local"] is True
    assert document["enabled"] is True
    assert document["settings"] == {
        "content_speech_model": "large-v3",
        "content_speech_device": "auto",
        "content_speech_compute_type": "int8_float16",
        "content_speech_cpu_threads": 8,
        "content_speech_model_download": "never",
    }
    assert document["install_command"] == INSTALL_COMMAND


def test_the_audit_uses_the_machine_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[Any] = []

    def fake_transcriber_for(choice: str, model: Any) -> Any:
        seen.append((choice, model))
        return transcriber_for("off", SpeechSettings())

    monkeypatch.setattr(content_speech, "transcriber_for", fake_transcriber_for)
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        service.update_settings(
            {"content_speech_recognition": "local_whisper", "content_speech_cpu_threads": 4}
        )
        service._content_auditor(service._settings())
    finally:
        service.close()

    ((choice, model),) = seen
    assert choice == "local_whisper"
    assert model == SpeechSettings("large-v3", "cpu", "int8", 4, False)
