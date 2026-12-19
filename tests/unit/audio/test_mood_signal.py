"""The local mood worker can abstain and has a closed label set."""

import tomllib
from pathlib import Path

import pytest

from beatneat.audio import mood_signal
from beatneat.audio.mood_signal import classify_mood, verify_checkpoint


def test_mood_availability_requires_the_pinned_inference_packages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = Path(__file__).resolve().parents[3] / "pyproject.toml"
    extra = tomllib.loads(project.read_text("utf-8"))["project"]["optional-dependencies"]["mood"]
    installed = dict(spec.split("==") for spec in extra if "==" in spec)
    installed["torch"] += "+cpu"
    monkeypatch.setattr(mood_signal, "version", installed.__getitem__)
    assert mood_signal.mood_addon_available()
    for name in ("torch", "transformers", "onnxruntime"):
        with monkeypatch.context() as wrong:
            wrong.setitem(installed, name, "0.0.0")
            assert not mood_signal.mood_addon_available()


def test_joint_classification_can_abstain_on_either_axis() -> None:
    assert classify_mood(0.2, 0.4, cutoff=0.1).mood == "Upbeat"
    assert classify_mood(0.2, -0.4, cutoff=0.1).mood == "Tense"
    assert classify_mood(-0.2, 0.4, cutoff=0.1).mood == "Calm"
    assert classify_mood(-0.2, -0.4, cutoff=0.1).mood == "Melancholy"
    assert classify_mood(0.2, -0.09, cutoff=0.1).mood is None
    assert classify_mood(0.09, -0.4, cutoff=0.1).mood is None
    assert classify_mood(float("nan"), 0.4, cutoff=0.1).mood is None
    assert classify_mood(0.2, 0.4, cutoff=float("inf")).mood is None


def test_checkpoint_refuses_unverified_model_before_runtime_load(tmp_path: Path) -> None:
    (tmp_path / "config.json").write_bytes(b"x" * 5390)
    with pytest.raises(ValueError, match=r"config\.json"):
        verify_checkpoint(tmp_path)


def test_checkpoint_rejects_unapproved_adapter_config(tmp_path: Path) -> None:
    (tmp_path / "adapter_config.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="unexpected files"):
        verify_checkpoint(tmp_path)
