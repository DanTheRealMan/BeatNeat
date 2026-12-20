import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType


def _load_script() -> ModuleType:
    path = Path(__file__).resolve().parents[2] / "scripts" / "generate_release_evidence.py"
    spec = importlib.util.spec_from_file_location("generate_release_evidence", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_release_evidence_binds_artifacts_lock_and_git_tree(tmp_path: Path) -> None:
    root = tmp_path / "repository"
    root.mkdir()
    (root / "pyproject.toml").write_text(
        '[project]\nname = "beatneat"\nversion = "0.3.0"\n', encoding="utf-8"
    )
    (root / "uv.lock").write_text(
        'version = 1\n[[package]]\nname = "Example_Dep"\nversion = "1.2.3"\n',
        encoding="utf-8",
    )
    artifact = root / "dist" / "mp3-cleaner.exe"
    artifact.parent.mkdir()
    artifact.write_bytes(b"release-bytes")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "fixture"], cwd=root, check=True)
    module = _load_script()

    checksum, sbom_path, provenance_path = module.generate_release_evidence(
        root, (artifact,), root / "dist" / "release-evidence"
    )

    assert "mp3-cleaner.exe" in checksum.read_text(encoding="utf-8")
    sbom = json.loads(sbom_path.read_text(encoding="utf-8"))
    assert sbom["bomFormat"] == "CycloneDX"
    assert sbom["specVersion"] == "1.6"
    assert sbom["components"] == [
        {
            "bom-ref": "pkg:pypi/example-dep@1.2.3",
            "name": "example-dep",
            "purl": "pkg:pypi/example-dep@1.2.3",
            "type": "library",
            "version": "1.2.3",
        }
    ]
    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    assert provenance["predicateType"] == "https://slsa.dev/provenance/v1"
    assert provenance["subject"][0]["name"] == "mp3-cleaner.exe"
