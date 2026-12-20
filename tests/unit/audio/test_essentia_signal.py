from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from beatneat.audio.essentia_signal import ESSENTIA_ASSETS, ModelAsset, read_model_asset


def test_pinned_model_asset_rejects_wrong_digest_and_excess_input(tmp_path: Path) -> None:
    file = tmp_path / "model.onnx"
    expected = b"official"
    asset = ModelAsset(file.name, len(expected), hashlib.sha256(expected).hexdigest(), "")

    file.write_bytes(expected)
    assert read_model_asset(tmp_path, asset) == expected

    for unverified in (b"tampered", b"official-extra", b""):
        file.write_bytes(unverified)
        with pytest.raises(ValueError, match=r"missing or unverified model\.onnx"):
            read_model_asset(tmp_path, asset)


def test_model_manifest_uses_only_official_essentia_origin_and_names() -> None:
    for asset in ESSENTIA_ASSETS:
        assert asset.url.startswith("https://essentia.upf.edu/models/")
        assert asset.url.rsplit("/", 1)[1] == asset.name
        assert Path(asset.name).name == asset.name
    assert len({asset.name for asset in ESSENTIA_ASSETS}) == 17
