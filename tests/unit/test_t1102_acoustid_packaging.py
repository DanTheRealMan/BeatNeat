"""A deliberately empty AcoustID application file still belongs in each distribution."""

import hashlib
from pathlib import Path

import pytest

_RESOURCE = "beatneat/assets/acoustid-application.txt"


def test_pyinstaller_bundle_requires_the_installed_file(tmp_path: Path):
    from scripts import build_windows

    root = Path(__file__).resolve().parents[2]
    assert (root / "src" / _RESOURCE).is_file()
    for name in ("BeatNeat Desktop.exe", "beatneat.exe"):
        (tmp_path / name).touch()
    marker = tmp_path / "_internal" / _RESOURCE
    marker.parent.mkdir(parents=True)
    with pytest.raises(RuntimeError, match="acoustid-application"):
        build_windows._verify_bundle(tmp_path)
    marker.mkdir()
    with pytest.raises(RuntimeError, match="acoustid-application"):
        build_windows._verify_bundle(tmp_path)
    marker.rmdir()
    for data in (b"", b"A1b2C3d4E5"):
        marker.write_bytes(data)
        build_windows._verify_bundle(tmp_path)


@pytest.mark.parametrize(("label", "prefix"), [("wheel", ""), ("sdist", "src/")])
def test_release_verifier_requires_acoustid_asset_even_if_omitted_from_source(
    monkeypatch, label, prefix
):
    from scripts import verify_release_artifacts as verifier

    members = {
        prefix + "beatneat/assets/" + name: b"test-icon"
        for name in ("beatneat.ico", "beatneat-icon.svg")
    }
    expected = dict(members)
    monkeypatch.setattr(
        verifier, "_git_blob_sha256", lambda tree, name: hashlib.sha256(expected[name]).digest()
    )

    def verify():
        return verifier._verify_archive(
            label,
            members,
            "synthetic",
            expected_names=set(expected),
            path_prefix="",
            migrations_dir="unused/",
            icon_path=prefix + "beatneat/assets/beatneat-icon.svg",
        )

    resource = prefix + _RESOURCE
    assert any(resource in error for error in verify())
    expected[resource] = members[resource] = b""
    assert not verify()
    members[resource] = b"A1b2C3d4E5"
    assert verify() and "A1b2C3d4E5" not in repr(verify())
    expected[resource] = members[resource]
    assert not verify()
