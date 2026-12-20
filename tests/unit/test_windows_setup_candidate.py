"""Only verified, unsigned Windows setup candidates may reach the manual job's artifact."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml
from scripts.generate_release_evidence import generate_release_evidence

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/windows-setup.yml"
INSTALLER = "beatneat-1.2.3-setup.exe"
ARCHIVE = "beatneat-1.2.3.tar.gz"
WHEEL = "beatneat-1.2.3-py3-none-any.whl"


def test_setup_is_manual_read_only_and_uploads_only_the_checked_directory() -> None:
    source = WORKFLOW.read_text("utf-8")
    workflow = yaml.safe_load(source)
    # PyYAML also accepts an unquoted 'on' as the YAML 1.1 boolean True.
    assert workflow.get("on", workflow.get(True)) == {"workflow_dispatch": None}
    assert workflow["permissions"] == {"contents": "read"}
    assert set(workflow["jobs"]) == {"build", "attest"}
    job = workflow["jobs"]["build"]
    assert job["runs-on"] == "windows-2025"
    assert "permissions" not in job and "environment" not in job
    assert 0 < job["timeout-minutes"] <= 60
    assert not re.search(
        r"secrets|signpath|github\.token|gh release|continue-on-error", source, re.I
    )
    actions = [step["uses"] for step in job["steps"] if "uses" in step]
    assert [ref.split("@")[0] for ref in actions] == [
        "actions/checkout",
        "actions/setup-python",
        "astral-sh/setup-uv",
        "actions/upload-artifact",
    ]
    assert all(re.fullmatch(r"[^@]+@[0-9a-f]{40}", ref) for ref in actions)
    checkout, python, uv, *build, upload = job["steps"]
    assert checkout["with"] == {"ref": "${{ github.sha }}", "persist-credentials": False}
    assert python["with"] == {"python-version": "3.12.10", "architecture": "x64"}
    assert uv["with"] == {"version": "0.12.1", "enable-cache": False}
    commands = "\n".join(step["run"] for step in build)
    expected = [
        "GITHUB_SHA",
        "uv sync --frozen",
        "uv lock --check",
        "uv build --no-build-isolation --wheel --sdist --offline",
        "scripts/build_windows.py --keep-sqlite-package --iscc",
        "python -m scripts.windows_setup_candidate",
    ]
    assert [commands.index(item) for item in expected] == sorted(
        commands.index(item) for item in expected
    )
    assert "${{" not in commands
    assert "$name -cne 'BeatNeat'" in commands
    assert '"$($info.ProductName)".Trim()' in commands
    assert "$product -cne $version" in commands
    assert "BeatNeat Desktop.exe" in commands and "beatneat.exe" in commands
    assert upload["uses"] == actions[-1] and "if" not in upload
    assert upload["with"]["path"] == "dist/setup-candidate/"
    assert upload["with"]["if-no-files-found"] == "error"
    assert "${{ github.sha }}" in upload["with"]["name"]
    assert "unsigned" in upload["with"]["name"]


def test_public_setup_attests_only_the_three_release_files_from_this_build() -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text("utf-8"))
    build = workflow["jobs"]["build"]
    job = workflow["jobs"]["attest"]
    assert job["needs"] == "build"
    assert job["if"] == (
        "github.event_name == 'workflow_dispatch' && "
        "github.event.repository.visibility == 'public' && "
        "toJSON(github.event.repository.fork) == 'false' && "
        "github.repository == 'DanTheRealMan/BeatNeat' && "
        "github.repository_id == '1498719732' && "
        "github.ref == format('refs/heads/{0}', github.event.repository.default_branch) && "
        "needs.build.outputs.artifact != '' && needs.build.outputs.version != ''"
    )
    assert job["permissions"] == {"contents": "read", "id-token": "write", "attestations": "write"}
    upload = build["steps"][-1]
    assert build["outputs"]["artifact"] == "${{ steps.upload.outputs.artifact-id }}"
    assert upload["id"] == "upload"
    download, attest = job["steps"]
    assert download["uses"].startswith("actions/download-artifact@")
    assert download["with"] == {
        "artifact-ids": "${{ needs.build.outputs.artifact }}",
        "path": "candidate/",
        "merge-multiple": True,
    }
    assert attest["uses"].startswith("actions/attest@")
    assert list(attest["with"]) == ["subject-path"]
    version = "${{ needs.build.outputs.version }}"
    assert build["outputs"]["version"] == "${{ steps.verify.outputs.version }}"
    verify = next(step for step in build["steps"] if step.get("id") == "verify")
    assert '"version=$version" >> $env:GITHUB_OUTPUT' in verify["run"]
    assert attest["with"]["subject-path"].splitlines() == [
        f"candidate/beatneat-{version}-setup.exe",
        f"candidate/beatneat-{version}.tar.gz",
        "candidate/checksums.sha256",
    ]
    assert "paid plan" in WORKFLOW.read_text("utf-8")


def test_readme_links_to_download_checks_once_at_the_end_of_installation() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert readme.count("](docs/code-signing-policy.md)") == 1
    link = "[How to check a download](docs/code-signing-policy.md)."
    install = readme.split("\n### Install\n", 1)[1].split("\n#", 1)[0]
    assert install.rstrip().endswith(link)


def test_signing_policy_is_a_draft_with_named_review_and_approval_roles() -> None:
    text = (ROOT / "docs/code-signing-policy.md").read_text(encoding="utf-8")
    assert text.startswith("# Code signing policy")
    assert "draft" in text.lower() and "unsigned" in text.lower()
    assert "https://signpath.org/terms" in text and "](privacy.md)" in text
    for role in ("Authors", "Reviewers", "Approvers"):
        assert f"| {role} | DanTheRealMan |" in text
    assert "To be confirmed" not in text
    assert "two-factor authentication" in text.lower()
    assert "pull request" in text and "by hand" in text
    for command in ("Get-FileHash", "Get-AuthenticodeSignature"):
        assert command in text


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


@pytest.fixture
def checkout(tmp_path: Path) -> tuple[Path, str]:
    root = tmp_path / "test source"
    root.mkdir()
    (root / "pyproject.toml").write_text('[project]\nname="beatneat"\nversion="1.2.3"\n')
    (root / "uv.lock").write_text('[[package]]\nname="example"\nversion="1.0"\n')
    (root / ".gitignore").write_text("dist/\n")
    _git(root, "init", "-q")
    _git(root, "add", ".")
    _git(
        root, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "a"
    )
    dist = root / "dist"
    installer = dist / "windows-installer" / INSTALLER
    desktop = dist / "windows-app/BeatNeat/BeatNeat Desktop.exe"
    for artifact in (installer, desktop, dist / ARCHIVE, dist / WHEEL):
        artifact.parent.mkdir(exist_ok=True, parents=True)
        artifact.write_bytes(artifact.name.encode())
    generate_release_evidence(root, (desktop, installer), dist / "release-evidence")
    return root, _git(root, "rev-parse", "HEAD")


def test_candidate_binds_only_the_two_updater_files_to_the_dispatched_commit(
    checkout: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts import windows_setup_candidate as candidate

    root, commit = checkout
    output = root / "dist/setup-candidate"
    checked = []
    monkeypatch.setattr(candidate, "_verify_archives", lambda *args: checked.append(args))
    candidate.stage(root, commit)
    assert checked == [(root, commit, root / "dist" / WHEEL, output / ARCHIVE)]
    assert {path.name for path in output.iterdir()} == {
        INSTALLER,
        ARCHIVE,
        "checksums.sha256",
        "bom.cdx.json",
        "provenance.intoto.json",
    }
    hashes = {name: hashlib.sha256(name.encode()).hexdigest() for name in (INSTALLER, ARCHIVE)}
    for name, digest in hashes.items():
        assert hashlib.sha256((output / name).read_bytes()).hexdigest() == digest
    assert (output / "checksums.sha256").read_text().splitlines() == [
        f"{digest}  {name}" for name, digest in hashes.items()
    ]
    statement = json.loads((output / "provenance.intoto.json").read_bytes())
    assert statement["subject"] == [
        {"name": name, "digest": {"sha256": digest}} for name, digest in hashes.items()
    ]
    definition = statement["predicate"]["buildDefinition"]
    assert definition["resolvedDependencies"][0]["digest"] == {
        "gitCommit": commit,
        "gitTree": _git(root, "rev-parse", "HEAD^{tree}"),
    }
    bom = json.loads((output / "bom.cdx.json").read_bytes())
    assert bom["metadata"]["component"]["version"] == "1.2.3"
    assert bom["components"][0]["name"] == "example"


@pytest.mark.parametrize(
    "change",
    [
        "commit",
        "dirty",
        "stale",
        "setup",
        "missing-archive",
        "checksums.sha256",
        "bom.cdx.json",
        "provenance.intoto.json",
    ],
)
def test_candidate_rejects_stale_or_mismatched_inputs(
    checkout: tuple[Path, str], change: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts import windows_setup_candidate as candidate

    root, commit = checkout
    dist = root / "dist"
    monkeypatch.setattr(candidate, "_verify_archives", lambda *args: None)
    if change == "commit":
        commit = commit[:8]
    elif change == "dirty":
        (root / "untracked.py").write_bytes(b"untracked")
    elif change == "stale":
        (dist / "setup-candidate").mkdir()
        (dist / "setup-candidate/old.exe").write_bytes(b"old")
    elif change == "setup":
        (dist / "windows-installer" / INSTALLER).write_bytes(b"changed")
    elif change == "missing-archive":
        (dist / ARCHIVE).rename(dist / "beatneat-1.2.2.tar.gz")
    elif change == "checksums.sha256":
        (dist / "release-evidence" / change).unlink()
    else:
        (dist / "release-evidence" / change).write_bytes(b"{}")

    with pytest.raises((ValueError, OSError)):
        candidate.stage(root, commit)
    assert not (dist / "setup-candidate/checksums.sha256").exists()


def test_archive_verification_requires_public_exact_tree_and_propagates_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts import windows_setup_candidate as candidate

    def fail(command: list[str], *, cwd: Path, check: bool) -> None:
        assert cwd == tmp_path and check
        assert Path(command[1]).name == "verify_release_artifacts.py"
        assert "--public" in command
        assert command[command.index("--tree") + 1] == "selected"
        assert Path(command[command.index("--wheel") + 1]) == tmp_path / WHEEL
        assert Path(command[command.index("--sdist") + 1]) == tmp_path / ARCHIVE
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(subprocess.CalledProcessError):
        candidate._verify_archives(tmp_path, "selected", tmp_path / WHEEL, tmp_path / ARCHIVE)
