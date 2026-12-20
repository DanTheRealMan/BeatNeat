"""Adversarial regressions for the exact-tree release artifact verifier."""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import os
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
VERIFIER = PROJECT_ROOT / "scripts" / "verify_release_artifacts.py"
SDIST_EXCLUDED_PREFIXES = ("graphify-out/",)
SDIST_EXCLUDED_PATHS: frozenset[str] = frozenset()
PROJECT_VERSION = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
    "project"
]["version"]
DIST_INFO = f"beatneat-{PROJECT_VERSION}.dist-info"


def test_a_project_that_reintroduces_the_retired_console_command_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts import verify_release_artifacts as verifier

    raw = (PROJECT_ROOT / "pyproject.toml").read_bytes()
    if b"mp3-cleaner =" not in raw:
        raw = raw.replace(
            b"[project.scripts]", b'[project.scripts]\nmp3-cleaner = "beatneat.__main__:main"'
        )
    monkeypatch.setattr(verifier, "_git_blob", lambda tree, path: raw)
    with pytest.raises(ValueError, match="command"):
        verifier._project_metadata("fixture")


def _tree_files(tree: str) -> dict[str, bytes]:
    archive_bytes = subprocess.check_output(["git", "archive", tree], cwd=PROJECT_ROOT)
    with tarfile.open(fileobj=io.BytesIO(archive_bytes)) as archive:
        return {
            member.name: archive.extractfile(member).read()
            for member in archive.getmembers()
            if member.isfile() and archive.extractfile(member) is not None
        }


def _write_wheel(
    path: Path, members: dict[str, bytes], *, symlinks: frozenset[str] = frozenset()
) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(members.items()):
            if name in symlinks:
                info = zipfile.ZipInfo(name)
                info.create_system = 3
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                archive.writestr(info, data)
            else:
                archive.writestr(name, data)


def _replace_wheel_member_with_raw_longer_name(
    path: Path, logical_name: str, raw_name: bytes
) -> None:
    """Rewrite one raw ZIP name while preserving a valid central/local structure."""
    logical = logical_name.encode("utf-8")
    assert raw_name.startswith(logical)
    delta = len(raw_name) - len(logical)
    assert delta > 0
    data = bytearray(path.read_bytes())

    local = data.find(b"PK\x03\x04")
    while local >= 0:
        name_length = struct.unpack_from("<H", data, local + 26)[0]
        extra_length = struct.unpack_from("<H", data, local + 28)[0]
        compressed_size = struct.unpack_from("<I", data, local + 18)[0]
        name_start = local + 30
        name_end = name_start + name_length
        if bytes(data[name_start:name_end]) == logical:
            target_local = local
            struct.pack_into("<H", data, local + 26, len(raw_name))
            data[name_start:name_end] = raw_name
            break
        local = name_end + extra_length + compressed_size
        if data[local : local + 4] != b"PK\x03\x04":
            local = -1
    else:
        raise AssertionError(f"local ZIP member not found: {logical_name}")

    end = data.rfind(b"PK\x05\x06")
    original_central_offset = struct.unpack_from("<I", data, end + 16)[0]
    central_offset = original_central_offset + delta
    central = central_offset
    while data[central : central + 4] == b"PK\x01\x02":
        name_length = struct.unpack_from("<H", data, central + 28)[0]
        extra_length = struct.unpack_from("<H", data, central + 30)[0]
        comment_length = struct.unpack_from("<H", data, central + 32)[0]
        relative_offset = struct.unpack_from("<I", data, central + 42)[0]
        if relative_offset > target_local:
            struct.pack_into("<I", data, central + 42, relative_offset + delta)
        name_start = central + 46
        name_end = name_start + name_length
        if bytes(data[name_start:name_end]) == logical:
            struct.pack_into("<H", data, central + 28, len(raw_name))
            data[name_start:name_end] = raw_name
            central = name_start + len(raw_name) + extra_length + comment_length
            continue
        central = name_end + extra_length + comment_length

    end = data.rfind(b"PK\x05\x06")
    central_size = struct.unpack_from("<I", data, end + 12)[0]
    struct.pack_into("<I", data, end + 12, central_size + delta)
    struct.pack_into("<I", data, end + 16, central_offset)
    path.write_bytes(data)


def _write_sdist(
    path: Path,
    members: dict[str, bytes],
    *,
    symlinks: tuple[tuple[str, str], ...] = (),
    duplicate_root: bool = False,
) -> None:
    with tarfile.open(path, "w:gz") as archive:
        root = tarfile.TarInfo(f"beatneat-{PROJECT_VERSION}")
        root.type = tarfile.DIRTYPE
        root.mtime = 0
        archive.addfile(root)
        if duplicate_root:
            archive.addfile(root)
        for name, data in sorted(members.items()):
            info = tarfile.TarInfo(f"beatneat-{PROJECT_VERSION}/{name}")
            info.size = len(data)
            info.mtime = 0
            archive.addfile(info, io.BytesIO(data))
        for name, target in symlinks:
            info = tarfile.TarInfo(f"beatneat-{PROJECT_VERSION}/{name}")
            info.type = tarfile.SYMTYPE
            info.linkname = target
            info.mtime = 0
            archive.addfile(info)


def _run_verifier(tree: str, wheel: Path, sdist: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(VERIFIER),
            "--tree",
            tree,
            "--wheel",
            str(wheel),
            "--sdist",
            str(sdist),
        ],
        cwd=PROJECT_ROOT,
        capture_output=True,
        check=False,
        text=True,
    )


def _artifact_paths(tmp_path: Path) -> tuple[Path, Path]:
    return (
        tmp_path / f"beatneat-{PROJECT_VERSION}-py3-none-any.whl",
        tmp_path / f"beatneat-{PROJECT_VERSION}.tar.gz",
    )


def _metadata(files: dict[str, bytes]) -> bytes:
    project = tomllib.loads(files["pyproject.toml"].decode("utf-8"))["project"]
    lines = [
        "Metadata-Version: 2.4",
        f"Name: {project['name']}",
        f"Version: {project['version']}",
        f"Summary: {project['description']}",
        *(f"Project-URL: {key}, {value}" for key, value in project["urls"].items()),
        *(f"Author: {author['name']}" for author in project["authors"]),
        # 0.8.x (unreleased; part Y8): an SPDX expression (PEP 639) is License-Expression.
        (
            f"License-Expression: {project['license']}"
            if isinstance(project["license"], str)
            else f"License: {project['license']['text']}"
        ),
        "License-File: LICENSE.md",
        f"Requires-Python: {project['requires-python']}",
        *(f"Requires-Dist: {requirement}" for requirement in project["dependencies"]),
        # Optional extras as a build backend writes them (0.7.97's `speech`).
        *(f"Provides-Extra: {extra}" for extra in project.get("optional-dependencies", {})),
        *(
            f"Requires-Dist: {requirement}; extra == '{extra}'"
            for extra, requirements in project.get("optional-dependencies", {}).items()
            for requirement in requirements
        ),
        "Description-Content-Type: text/markdown",
        "",
    ]
    header = ("\n".join(lines) + "\n").encode()
    return header + files["README.md"].replace(b"\r\n", b"\n")


def _record(members: dict[str, bytes]) -> bytes:
    record_path = f"{DIST_INFO}/RECORD"
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    for name, data in sorted(members.items()):
        if name == record_path:
            continue
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        writer.writerow((name, f"sha256={digest}", str(len(data))))
    writer.writerow((record_path, "", ""))
    return output.getvalue().encode()


def _valid_wheel_members(files: dict[str, bytes]) -> dict[str, bytes]:
    members = {
        name.removeprefix("src/"): data
        for name, data in files.items()
        if name.startswith(("src/beatneat/", "src/mp3_cleaner/"))
    }
    scripts = tomllib.loads(files["pyproject.toml"].decode("utf-8"))["project"]["scripts"]
    entry_points = "[console_scripts]\n" + "".join(
        f"{name} = {target}\n" for name, target in sorted(scripts.items())
    )
    members.update(
        {
            f"{DIST_INFO}/METADATA": _metadata(files),
            f"{DIST_INFO}/WHEEL": (
                b"Wheel-Version: 1.0\nGenerator: test-harness\n"
                b"Root-Is-Purelib: true\nTag: py3-none-any\n"
            ),
            f"{DIST_INFO}/entry_points.txt": entry_points.encode(),
            f"{DIST_INFO}/licenses/LICENSE.md": files["LICENSE.md"],
        }
    )
    members[f"{DIST_INFO}/RECORD"] = _record(members)
    return members


def _valid_sdist_members(files: dict[str, bytes]) -> dict[str, bytes]:
    members = {
        name: data
        for name, data in files.items()
        if name not in SDIST_EXCLUDED_PATHS and not name.startswith(SDIST_EXCLUDED_PREFIXES)
    }
    members["PKG-INFO"] = _metadata(files)
    return members


def _tree_and_files() -> tuple[str, dict[str, bytes]]:
    descriptor, index_name = tempfile.mkstemp(prefix="mp3-cleaner-test-index-")
    os.close(descriptor)
    index_path = Path(index_name)
    index_path.unlink()
    environment = {**os.environ, "GIT_INDEX_FILE": str(index_path)}
    try:
        subprocess.run(
            ["git", "read-tree", "HEAD"],
            cwd=PROJECT_ROOT,
            env=environment,
            check=True,
        )
        subprocess.run(
            ["git", "add", "-A", "--", "."],
            cwd=PROJECT_ROOT,
            env=environment,
            check=True,
        )
        tree = subprocess.check_output(
            ["git", "write-tree"], cwd=PROJECT_ROOT, env=environment, text=True
        ).strip()
    finally:
        index_path.unlink(missing_ok=True)
    return tree, _tree_files(tree)


def test_verifier_accepts_complete_exact_tree_artifacts(tmp_path: Path) -> None:
    """A standards-shaped complete baseline proves the adversarial harness can succeed."""
    tree, files = _tree_and_files()
    wheel, sdist = _artifact_paths(tmp_path)
    _write_wheel(wheel, _valid_wheel_members(files))
    _write_sdist(sdist, _valid_sdist_members(files))

    result = _run_verifier(tree, wheel, sdist)

    assert result.returncode == 0, result.stderr
    assert "OK:" in result.stdout


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (
            "_ATTRIBUTION_APPROVED = False\n_PUBLIC_USE_APPROVED = False",
            "project metadata is absent",
        ),
        (
            "_ATTRIBUTION_APPROVED = True\n_PUBLIC_USE_APPROVED = False",
            "Public builds must keep Last.fm genre evidence off",
        ),
        (
            "_ATTRIBUTION_APPROVED = True\n_PUBLIC_USE_APPROVED = True",
            "project metadata is absent",
        ),
        ("_ATTRIBUTION_APPROVED = True", "_PUBLIC_USE_APPROVED must be one literal boolean"),
        (
            "_ATTRIBUTION_APPROVED = True\n_PUBLIC_USE_APPROVED = 1",
            "_PUBLIC_USE_APPROVED must be one literal boolean",
        ),
        (
            "_ATTRIBUTION_APPROVED = True\n_PUBLIC_USE_APPROVED = True\n"
            "if some_condition:\n    _PUBLIC_USE_APPROVED = False",
            "_PUBLIC_USE_APPROVED must be one literal boolean",
        ),
    ],
)
def test_public_lastfm_hold_reads_the_candidate_tree(
    tmp_path: Path, source: str, message: str
) -> None:
    provider = tmp_path / "src/beatneat/providers/lastfm_top_tags.py"
    provider.parent.mkdir(parents=True)
    provider.write_text(source + "\n", encoding="utf-8")
    subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "src"], cwd=tmp_path, check=True)
    tree = subprocess.check_output(["git", "write-tree"], cwd=tmp_path, text=True).strip()
    provider.write_text(
        "_ATTRIBUTION_APPROVED = True\n_PUBLIC_USE_APPROVED = True\n", encoding="utf-8"
    )
    result = subprocess.run(
        [
            sys.executable,
            str(VERIFIER),
            "--tree",
            tree,
            "--public",
            "--wheel",
            "unneeded.whl",
            "--sdist",
            "unneeded.tar.gz",
        ],
        cwd=tmp_path,
        capture_output=True,
        check=False,
        text=True,
    )

    assert result.returncode == 1
    assert message in result.stderr


def test_verifier_rejects_archives_missing_expected_tracked_files(tmp_path: Path) -> None:
    """A matching subset of package files must not satisfy exact-tree verification."""
    tree, files = _tree_and_files()
    subset_paths = {
        name
        for name in files
        if name == "src/beatneat/assets/beatneat-icon.svg"
        or (
            name.startswith("src/beatneat/db/migrations/versions/")
            and name.endswith(".py")
            and "__init__" not in name
        )
    }
    wheel, sdist = _artifact_paths(tmp_path)
    _write_wheel(wheel, {name.removeprefix("src/"): files[name] for name in subset_paths})
    _write_sdist(sdist, {name: files[name] for name in subset_paths})

    result = _run_verifier(tree, wheel, sdist)

    assert result.returncode != 0
    assert "missing expected tracked files" in result.stderr
    for name in ("beatneat/assets/beatneat.ico",):
        assert f"wheel: missing packaged icon {name}" in result.stderr
        assert f"sdist: missing packaged icon src/{name}" in result.stderr


@pytest.mark.parametrize("label, prefix", [("wheel", ""), ("sdist", "src/")])
def test_retired_icons_are_rejected_even_if_the_tree_keeps_a_matching_copy(
    monkeypatch: pytest.MonkeyPatch, label: str, prefix: str
) -> None:
    from scripts import verify_release_artifacts as verifier

    assets = f"{prefix}beatneat/assets/"
    members = {
        assets + "beatneat.ico": b"new icon",
        assets + "beatneat-icon.svg": b"new drawing",
        assets + "mp3-cleaner.ico": b"new icon",
        assets + "mp3-cleaner.svg": b"new drawing",
    }
    monkeypatch.setattr(
        verifier, "_git_blob_sha256", lambda tree, name: hashlib.sha256(members[name]).digest()
    )
    errors = verifier._verify_archive(
        label,
        members,
        "synthetic",
        expected_names=set(members),
        path_prefix="",
        migrations_dir="unused/",
        icon_path=assets + "beatneat-icon.svg",
    )
    for name in ("mp3-cleaner.ico", "mp3-cleaner.svg"):
        assert f"{label}: retired shortcut icon {assets}{name}" in errors


def test_verifier_rejects_tampered_wheel_record(tmp_path: Path) -> None:
    """Generated wheel RECORD integrity is part of artifact verification."""
    tree, files = _tree_and_files()
    wheel_members = _valid_wheel_members(files)
    wheel_members[f"{DIST_INFO}/RECORD"] = b""
    wheel, sdist = _artifact_paths(tmp_path)
    _write_wheel(wheel, wheel_members)
    _write_sdist(sdist, _valid_sdist_members(files))

    result = _run_verifier(tree, wheel, sdist)

    assert result.returncode != 0
    assert "RECORD" in result.stderr


@pytest.mark.parametrize(
    ("tamper", "expected_error"),
    [
        ("dependency", "Requires-Dist"),
        ("wheel-version", "Wheel-Version"),
        ("entry-point", "entry-point"),
        ("license", "license"),
    ],
)
def test_verifier_rejects_recomputed_generated_metadata_tampering(
    tmp_path: Path, tamper: str, expected_error: str
) -> None:
    """Internally consistent generated metadata must still match the exact source tree."""
    tree, files = _tree_and_files()
    wheel_members = _valid_wheel_members(files)
    if tamper == "dependency":
        metadata_path = f"{DIST_INFO}/METADATA"
        wheel_members[metadata_path] = wheel_members[metadata_path].replace(
            b"\n\n", b"\nRequires-Dist: hostile-package==9.9\n\n", 1
        )
    elif tamper == "wheel-version":
        wheel_members[f"{DIST_INFO}/WHEEL"] = (
            b"Wheel-Version: 9.9\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
        )
    elif tamper == "entry-point":
        wheel_members[f"{DIST_INFO}/entry_points.txt"] += b"other = hostile.module:main\n"
    else:
        wheel_members[f"{DIST_INFO}/licenses/LICENSE.md"] = b"not the exact-tree license\n"
    wheel_members[f"{DIST_INFO}/RECORD"] = _record(wheel_members)
    wheel, sdist = _artifact_paths(tmp_path)
    _write_wheel(wheel, wheel_members)
    _write_sdist(sdist, _valid_sdist_members(files))

    result = _run_verifier(tree, wheel, sdist)

    assert result.returncode != 0
    assert expected_error in result.stderr


def test_verifier_rejects_forbidden_sdist_symlink(tmp_path: Path) -> None:
    """Non-regular members cannot hide forbidden paths or a second source of bytes."""
    tree, files = _tree_and_files()
    wheel, sdist = _artifact_paths(tmp_path)
    _write_wheel(wheel, _valid_wheel_members(files))
    _write_sdist(
        sdist,
        _valid_sdist_members(files),
        symlinks=(("graphify-out/leak", "../../.env"),),
    )

    result = _run_verifier(tree, wheel, sdist)

    assert result.returncode != 0
    assert "non-regular" in result.stderr or "forbidden" in result.stderr


@pytest.mark.parametrize("tamper", ["missing", "dependency"])
def test_verifier_rejects_missing_or_tampered_sdist_metadata(tmp_path: Path, tamper: str) -> None:
    """The sdist PKG-INFO must exist and match exact-tree project metadata."""
    tree, files = _tree_and_files()
    sdist_members = _valid_sdist_members(files)
    if tamper == "missing":
        del sdist_members["PKG-INFO"]
    else:
        sdist_members["PKG-INFO"] += b"Requires-Dist: hostile-package==9.9\n"
    wheel, sdist = _artifact_paths(tmp_path)
    _write_wheel(wheel, _valid_wheel_members(files))
    _write_sdist(sdist, sdist_members)

    result = _run_verifier(tree, wheel, sdist)

    assert result.returncode != 0
    assert "PKG-INFO" in result.stderr


def test_verifier_rejects_explicit_wheel_directory_member(tmp_path: Path) -> None:
    """The verifier inventories every wheel member instead of skipping directories."""
    tree, files = _tree_and_files()
    wheel_members = _valid_wheel_members(files)
    wheel_members["rogue/"] = b""
    wheel, sdist = _artifact_paths(tmp_path)
    _write_wheel(wheel, wheel_members)
    _write_sdist(sdist, _valid_sdist_members(files))

    result = _run_verifier(tree, wheel, sdist)

    assert result.returncode != 0
    assert "directory" in result.stderr or "unsafe archive member path" in result.stderr


@pytest.mark.parametrize(
    ("metadata_name", "duplicate_header"),
    [
        ("METADATA", b"Name: hostile-shadow-name"),
        ("WHEEL", b"Wheel-Version: 9.9"),
    ],
)
def test_verifier_rejects_duplicate_wheel_singleton_headers(
    tmp_path: Path, metadata_name: str, duplicate_header: bytes
) -> None:
    """Singleton wheel metadata fields cannot be shadowed by duplicate headers."""
    tree, files = _tree_and_files()
    wheel_members = _valid_wheel_members(files)
    metadata_path = f"{DIST_INFO}/{metadata_name}"
    anchor = b"Name: beatneat\n" if metadata_name == "METADATA" else b"Wheel-Version: 1.0\n"
    wheel_members[metadata_path] = wheel_members[metadata_path].replace(
        anchor, anchor + duplicate_header + b"\n", 1
    )
    wheel_members[f"{DIST_INFO}/RECORD"] = _record(wheel_members)
    wheel, sdist = _artifact_paths(tmp_path)
    _write_wheel(wheel, wheel_members)
    _write_sdist(sdist, _valid_sdist_members(files))

    result = _run_verifier(tree, wheel, sdist)

    assert result.returncode != 0
    assert "exactly once" in result.stderr


def test_verifier_rejects_duplicate_sdist_singleton_header(tmp_path: Path) -> None:
    """PKG-INFO singleton fields receive the same cardinality checks as wheel metadata."""
    tree, files = _tree_and_files()
    sdist_members = _valid_sdist_members(files)
    sdist_members["PKG-INFO"] = sdist_members["PKG-INFO"].replace(
        b"Name: beatneat\n", b"Name: beatneat\nName: hostile-shadow-name\n", 1
    )
    wheel, sdist = _artifact_paths(tmp_path)
    _write_wheel(wheel, _valid_wheel_members(files))
    _write_sdist(sdist, sdist_members)

    result = _run_verifier(tree, wheel, sdist)

    assert result.returncode != 0
    assert "Name must appear exactly once" in result.stderr


def test_verifier_rejects_wheel_symlink_member(tmp_path: Path) -> None:
    """Expected source bytes cannot be represented by a ZIP symlink entry."""
    tree, files = _tree_and_files()
    wheel_members = _valid_wheel_members(files)
    wheel, sdist = _artifact_paths(tmp_path)
    _write_wheel(wheel, wheel_members, symlinks=frozenset({"beatneat/__init__.py"}))
    _write_sdist(sdist, _valid_sdist_members(files))

    result = _run_verifier(tree, wheel, sdist)

    assert result.returncode != 0
    assert "non-regular" in result.stderr


def test_verifier_rejects_duplicate_sdist_root_directory(tmp_path: Path) -> None:
    """Duplicate root directory entries are part of the sdist inventory."""
    tree, files = _tree_and_files()
    wheel, sdist = _artifact_paths(tmp_path)
    _write_wheel(wheel, _valid_wheel_members(files))
    _write_sdist(sdist, _valid_sdist_members(files), duplicate_root=True)

    result = _run_verifier(tree, wheel, sdist)

    assert result.returncode != 0
    assert "duplicate archive member" in result.stderr


@pytest.mark.parametrize("artifact", ["wheel", "sdist"])
def test_verifier_rejects_malformed_requirement_that_normalizes_like_valid_input(
    tmp_path: Path, artifact: str
) -> None:
    """Malformed requirement syntax must fail instead of colliding after normalization."""
    tree, files = _tree_and_files()
    wheel_members = _valid_wheel_members(files)
    sdist_members = _valid_sdist_members(files)
    valid = b"Requires-Dist: keyring>=25,<26"
    malformed = b"Requires-Dist: keyring>=25,,<26"
    if artifact == "wheel":
        metadata_path = f"{DIST_INFO}/METADATA"
        wheel_members[metadata_path] = wheel_members[metadata_path].replace(valid, malformed, 1)
        wheel_members[f"{DIST_INFO}/RECORD"] = _record(wheel_members)
    else:
        sdist_members["PKG-INFO"] = sdist_members["PKG-INFO"].replace(valid, malformed, 1)
    wheel, sdist = _artifact_paths(tmp_path)
    _write_wheel(wheel, wheel_members)
    _write_sdist(sdist, sdist_members)

    result = _run_verifier(tree, wheel, sdist)

    assert result.returncode != 0
    assert "invalid requirement" in result.stderr


def test_verifier_rejects_raw_nul_in_wheel_member_name(tmp_path: Path) -> None:
    tree, files = _tree_and_files()
    wheel, sdist = _artifact_paths(tmp_path)
    _write_wheel(wheel, _valid_wheel_members(files))
    _write_sdist(sdist, _valid_sdist_members(files))
    logical_name = "beatneat/__init__.py"
    _replace_wheel_member_with_raw_longer_name(
        wheel, logical_name, logical_name.encode("utf-8") + b"\0evil"
    )

    result = _run_verifier(tree, wheel, sdist)

    assert result.returncode != 0
    assert "unsafe raw archive member path" in result.stderr


def test_verifier_rejects_wheel_metadata_body(tmp_path: Path) -> None:
    tree, files = _tree_and_files()
    wheel_members = _valid_wheel_members(files)
    wheel_path = f"{DIST_INFO}/WHEEL"
    wheel_members[wheel_path] += b"\nUNAPPROVED-BODY"
    wheel_members[f"{DIST_INFO}/RECORD"] = _record(wheel_members)
    wheel, sdist = _artifact_paths(tmp_path)
    _write_wheel(wheel, wheel_members)
    _write_sdist(sdist, _valid_sdist_members(files))

    result = _run_verifier(tree, wheel, sdist)

    assert result.returncode != 0
    assert "WHEEL body" in result.stderr
