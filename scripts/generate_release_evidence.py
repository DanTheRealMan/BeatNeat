"""Generate deterministic checksums, CycloneDX SBOM, and local SLSA provenance."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5


def generate_release_evidence(
    root: Path,
    artifacts: tuple[Path, ...],
    output_dir: Path,
) -> tuple[Path, Path, Path]:
    root = root.resolve()
    resolved_artifacts = tuple(sorted((path.resolve() for path in artifacts), key=lambda p: p.name))
    if not resolved_artifacts or any(not path.is_file() for path in resolved_artifacts):
        raise ValueError("Release evidence requires at least one existing artifact file.")
    if any(root not in path.parents for path in resolved_artifacts):
        raise ValueError("Release evidence artifacts must remain inside the repository.")
    output = output_dir.resolve()
    if root not in output.parents:
        raise ValueError("Release evidence output must remain inside the repository.")
    output.mkdir(parents=True, exist_ok=True)
    subjects = [
        {"name": path.name, "digest": {"sha256": _sha256(path)}} for path in resolved_artifacts
    ]
    checksum_path = output / "checksums.sha256"
    checksum_path.write_text(
        "".join(f"{item['digest']['sha256']}  {item['name']}\n" for item in subjects),
        encoding="utf-8",
        newline="\n",
    )
    packages = _locked_packages(root / "uv.lock")
    timestamp = _source_timestamp()
    bom = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "serialNumber": "urn:uuid:"
        + str(uuid5(NAMESPACE_URL, "|".join(item["digest"]["sha256"] for item in subjects))),
        "version": 1,
        "metadata": {
            "timestamp": timestamp,
            "component": {
                "type": "application",
                "name": "beatneat",
                "version": _project_version(root),
            },
        },
        "components": packages,
    }
    sbom_path = output / "bom.cdx.json"
    _write_json(sbom_path, bom)
    commit = _git(root, "rev-parse", "HEAD")
    tree = _git(root, "rev-parse", "HEAD^{tree}")
    dirty = bool(_git(root, "status", "--porcelain"))
    provenance = {
        "_type": "https://in-toto.io/Statement/v1",
        "subject": subjects,
        "predicateType": "https://slsa.dev/provenance/v1",
        "predicate": {
            "buildDefinition": {
                "buildType": "https://github.com/DanTheRealMan/beatneat/windows-package@v1",
                "externalParameters": {"version": _project_version(root)},
                "internalParameters": {
                    "source_date_epoch": os.environ.get("SOURCE_DATE_EPOCH", "0")
                },
                "resolvedDependencies": [
                    {
                        "uri": "git+https://github.com/DanTheRealMan/beatneat.git",
                        "digest": {"gitCommit": commit, "gitTree": tree},
                    }
                ],
            },
            "runDetails": {
                "builder": {"id": "https://github.com/DanTheRealMan/beatneat"},
                "metadata": {
                    "invocationId": commit,
                    "startedOn": timestamp,
                    "finishedOn": timestamp,
                },
                "byproducts": [{"name": "working-tree-dirty", "value": dirty}],
            },
        },
    }
    provenance_path = output / "provenance.intoto.json"
    _write_json(provenance_path, provenance)
    return checksum_path, sbom_path, provenance_path


def _locked_packages(lock_path: Path) -> list[dict[str, object]]:
    with lock_path.open("rb") as handle:
        lock = tomllib.load(handle)
    packages: list[dict[str, object]] = []
    for package in lock.get("package", []):
        name = package.get("name")
        version = package.get("version")
        if not isinstance(name, str) or not isinstance(version, str):
            continue
        normalized = name.replace("_", "-").lower()
        packages.append(
            {
                "type": "library",
                "name": normalized,
                "version": version,
                "purl": f"pkg:pypi/{normalized}@{version}",
                "bom-ref": f"pkg:pypi/{normalized}@{version}",
            }
        )
    packages.sort(key=lambda item: str(item["purl"]))
    return packages


def _project_version(root: Path) -> str:
    with (root / "pyproject.toml").open("rb") as handle:
        return str(tomllib.load(handle)["project"]["version"])


def _source_timestamp() -> str:
    seconds = int(os.environ.get("SOURCE_DATE_EPOCH", "0"))
    return datetime.fromtimestamp(seconds, tz=UTC).isoformat().replace("+00:00", "Z")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return result.stdout.strip()


def _write_json(path: Path, document: object) -> None:
    path.write_text(
        json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", action="append", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    outputs = generate_release_evidence(root, tuple(args.artifact), args.output_dir)
    for path in outputs:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
