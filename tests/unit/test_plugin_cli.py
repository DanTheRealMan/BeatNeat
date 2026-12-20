"""``beatneat plugin``: check, pack, the signing keys and the reviewed list (0.8.62, phase 4).

The keyring is a fake (a dictionary) for every test here; nothing reads or writes the real one
(Windows: the Credential Manager). Keys are made inside the test.
"""

from __future__ import annotations

import base64
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from tests.plugin_fixtures import COMPONENT

from beatneat import cli
from beatneat.application import plugin_signing
from beatneat.application.plugin_trust import parse_reviewed_list

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "plugins" / "capital-letters-check"


class FakeKeyring:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service_name: str, username: str) -> str | None:
        return self.values.get((service_name, username))

    def set_password(self, service_name: str, username: str, password: str) -> None:
        self.values[(service_name, username)] = password


@pytest.fixture
def keyring(monkeypatch: pytest.MonkeyPatch) -> FakeKeyring:
    fake = FakeKeyring()
    monkeypatch.setattr(plugin_signing, "default_backend", lambda: fake)
    return fake


def _run(capsys: pytest.CaptureFixture[str], *arguments: str) -> tuple[int, str, str]:
    code = cli.main(["plugin", *arguments])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_the_keys_are_made_in_the_keyring_and_only_public_halves_are_printed(
    keyring: FakeKeyring, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "reviewer.json"
    code, out, _ = _run(capsys, "key", "create", "--output", str(output))
    assert code == 0
    printed = json.loads(out)
    assert printed == json.loads(output.read_text(encoding="utf-8"))
    assert printed["role"] == "reviewer"
    assert set(printed) == {"role", "key_id", "public_key", "pin"}
    [stored] = keyring.values.values()
    assert stored not in out and stored not in output.read_text(encoding="utf-8")
    code, out, _ = _run(capsys, "key", "export")
    assert (code, json.loads(out)) == (0, printed)
    code, _, err = _run(capsys, "key", "create")
    assert code == 2 and "never replaced" in err
    code, out, _ = _run(capsys, "key", "create", "--role", "author")
    assert code == 0 and json.loads(out)["key_id"] != printed["key_id"]
    assert len(keyring.values) == 2


def test_check_pack_preview_and_sign_from_the_command_line(
    keyring: FakeKeyring, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "capital-letters-check"
    shutil.copytree(EXAMPLE, folder)
    code, out, _ = _run(capsys, "check", str(folder))
    assert code == 0
    assert out.startswith("plugin check capital-letters-check 1.0.0: passed")
    assert "No component was given" in out
    code, out, _ = _run(capsys, "check", str(folder), "--json")
    assert code == 0 and json.loads(out)["passed"] is True
    (folder / "LICENSE.txt").unlink()
    code, out, _ = _run(capsys, "check", str(folder))
    assert code == 1 and "problem: The plugin has no LICENSE.txt." in out
    shutil.copy(EXAMPLE / "LICENSE.txt", folder / "LICENSE.txt")

    # Pack with the author key, then preview and sign with the reviewer key.
    assert (
        _run(capsys, "key", "create", "--role", "author", "--output", str(tmp_path / "a.json"))[0]
        == 0
    )
    code, out, err = _run(
        capsys,
        "pack",
        str(folder),
        "--component",
        str(_component(tmp_path)),
        "--output",
        str(tmp_path / "out" / "caps.mp3cplugin"),
    )
    assert code == 0, err
    packed = json.loads(out)
    package = tmp_path / "out" / "caps.mp3cplugin"
    assert packed["package"] == str(package) and package.is_file()
    reviewer = _run(capsys, "key", "create")
    assert reviewer[0] == 0
    reviewer_key = json.loads(reviewer[1])
    common = [str(package), "--author-key", str(tmp_path / "a.json"), "--sequence", "1"]
    code, out, _ = _run(capsys, "review", "preview", *common, "--issued", "2026-11-27")
    assert code == 0
    assert "capital-letters-check 1.0.0 (caps.mp3cplugin)" in out
    assert f"package SHA-256:   {packed['package_sha256']}" in out
    assert f"component SHA-256: {packed['component_sha256']}" in out
    assert f"file list SHA-256: {packed['files_sha256']}" in out
    code, out, _ = _run(capsys, "review", "preview", *common, "--issued", "2026-11-27", "--json")
    preview: dict[str, Any] = json.loads(out)
    digest = preview["list_sha256"]
    assert digest in _run(capsys, "review", "preview", *common, "--issued", "2026-11-27")[1]
    signed_folder = tmp_path / "signed"
    code, _, err = _run(
        capsys,
        "review",
        "sign",
        *common,
        "--issued",
        "2026-11-28",
        "--confirm",
        digest,
        "--output",
        str(signed_folder),
    )
    assert code == 2 and "Preview again" in err and not signed_folder.exists()
    code, out, err = _run(
        capsys,
        "review",
        "sign",
        *common,
        "--issued",
        "2026-11-27",
        "--confirm",
        digest,
        "--output",
        str(signed_folder),
    )
    assert code == 0, err
    signed = json.loads(out)
    assert signed["list_sha256"] == digest
    assert signed["reviewer_key_id"] == reviewer_key["key_id"]
    data = (signed_folder / "reviewed.json").read_bytes()
    signature = (signed_folder / "reviewed.json.sig").read_bytes()
    keys = {reviewer_key["key_id"]: base64.b64decode(reviewer_key["public_key"])}
    reviewed = parse_reviewed_list(data, signature, keys)
    entry = reviewed.entry("capital-letters-check", "1.0.0")
    assert entry is not None and entry.package_sha256 == packed["package_sha256"]


def test_a_missing_author_key_is_a_plain_refusal(
    keyring: FakeKeyring, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = _run(
        capsys,
        "pack",
        str(EXAMPLE),
        "--component",
        str(_component(tmp_path)),
        "--output",
        str(tmp_path / "x.mp3cplugin"),
    )
    assert code == 2 and "There is no author key" in err
    assert not (tmp_path / "x.mp3cplugin").exists()


def _component(folder: Path) -> Path:
    path = folder / "plugin.wasm"
    path.write_bytes(COMPONENT)
    return path


class FailingKeyring(FakeKeyring):
    def set_password(self, service_name: str, username: str, password: str) -> None:
        raise RuntimeError("backend-detail-0123: the vault said no")


def test_a_failing_keyring_prints_the_app_s_own_words(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from beatneat.application.plugin_signing import KEYRING_REFUSED

    monkeypatch.setattr(plugin_signing, "default_backend", FailingKeyring)
    code, out, err = _run(capsys, "key", "create")
    assert code == 2 and KEYRING_REFUSED in err
    assert "backend-detail" not in err + out
