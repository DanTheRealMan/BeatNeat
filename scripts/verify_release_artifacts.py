"""Fail-closed release artifact verifier.

Confirms that wheel and sdist package sources are byte-bound to an exact Git tree,
that every archive member is safely inventoried, and that generated distribution
metadata, licensing, entry points, and RECORD are consistent with that tree.

Usage:
    python scripts/verify_release_artifacts.py --tree <git-ish> \
        --wheel dist/beatneat-0.2.0-py3-none-any.whl \
        --sdist dist/beatneat-0.2.0.tar.gz
"""

from __future__ import annotations

import argparse
import ast
import atexit
import base64
import configparser
import csv
import hashlib
import io
import re
import stat
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from collections import Counter
from email import policy
from email.message import Message
from email.parser import BytesParser
from pathlib import Path, PurePosixPath

from packaging.requirements import InvalidRequirement, Requirement

FORBIDDEN_SUBSTRINGS = (
    ".env",
    ".coverage",
    "inventory.sqlite3",
    "graphify-out",
    "/dist/",
)
SDIST_EXCLUDED_PREFIXES = ("graphify-out/",)
# Repository evidence is intentionally versioned but is not installable source.
# Keep this exact allowlist fail-closed; pyproject exclusions alone must not be
# able to silently remove arbitrary tracked files from release verification.
# (Empty: no single tracked file is excluded; generated coverage.xml is untracked.)
SDIST_EXCLUDED_PATHS: frozenset[str] = frozenset()
# 0.7.96 adds 0077_cleared_fields_regroup (part B; parts A and C have no migration). 0.7.97 adds
# 0078_mp2_conversions_agent_matches (part B, built as 0079; part A has no migration). 0.7.98 adds
# 0079_duplicate_user_data_carries (part A) and 0080_unsupported_media_files (part B, built on 0078
# and re-chained onto 0079 at the merge). 0.8.1 adds 0081_poster_riff_repairs. 0.8.4 adds
# 0082_library_statistics_snapshots (part C; parts A, B and D have no migration). The Albums view
# release adds 0083_cover_facts (part AF; part AV has no migration). 0.8.15 adds
# 0084_change_generations. 0.8.23 adds 0085_bulk_write_runs. 0.8.x (unreleased, part T) adds
# 0086_tool_run_workflow_history; part W adds 0087_candidate_why and the rename user-data carry
# 0088_rename_user_data_carries. 0.8.x (unreleased, part D) adds 0089_audio_repair_journal.
# 0.8.x (unreleased, part Y) adds 0090_fingerprint_failures.
# 0.8.x (unreleased, part Z) adds 0091_compressed_documents. 0.8.35 (part QB) adds
# 0092_schema_converge. 0.8.36 (part LM) adds 0093_inventory_genres and 0094_plain_sql_checks;
# part DQ adds 0095_duplicate_swap_proposals; part JX adds 0096_journal_lookup_columns. 0.8.37
# (part SC) adds 0097_evidence_reopen_index; part AC2 adds 0098_candidate_evidence_confidence;
# part AI adds 0099_ai_evidence; part LA adds 0100_frame_repair_trimmed_bytes; part RP adds
# 0101_decode_verifications. 0.8.38 added 0102_ai_provider_choices.
# The chain includes AcoustID contributions, the companion creation journal and
# 0109_review_release_keeps, the 0110 format conversion journal, 0111 audio leveling and
# 0112_cover_companion_copies, 0113_tempo_key_batches, 0114_plex_music_nfo and
# 0115_checkup_ranges, 0116_tag_editor_authority and 0117_duplicate_exclusions.
# 0118_plex_playlist_recipes and 0119_artist_image_transactions.
# 0120_checkup_file_changes adds distinct inventory-change counts.
# 0121_mood_axes indexes source-bound Mood Review confirmations.
# 0122_accuracy_reports keeps the accuracy reports and the refitted confidence models.
# 0127_custom_tag_values projects the custom text of each indexed file.
# 0129_saved_view_indexes adds the common track sorts and a custom projection generation.
# 0130_library_outside_changes stores scan observations of changes to indexed files.
# 0131_playlist_file_checkpoints guards playlist evidence for renames, removals and conversions.
# 0132_plex_playlist_repeats journals exact Plex repeat verification, removal and Undo.
# 0133_recognition_attempts reserves one paid recognition attempt per track.
# 0134_filename_rename_history restores missing former paths from committed renames.
# 0135_video_track_checks lets the remembered file checks hold a file's video track.
# 0136_browser_apply_consent fences one-use browser Apply admission and continuation.
# 0137_review_queue_indexes adds covering indexes for Review's candidate and evidence lookups.
# 0140_plugins records installed plugins, their append-only journal and proposal origins.
# 0150_media_server_follow_up journals media server follow-ups and keeps the history copy.
# 0160_genre_history_index covers the Genre explorer's reads of the tracks and years.
# 0161_approval_restore_events journals the approvals put back after a failed Apply.
# 0165_repair_receipt_pending records the frame trim's receipt before its swap.
# 0170_track_measurements keeps each track's current mood, tempo and key measurement outcome.
# 0171_media_server_playlist_snapshots keeps each JRiver playlist's order before a change.
# 0172_operation_run_pause_origin keeps who asked a run's Pause.
# 0173_review_choice_snapshots keeps Review choices and settled tags.
# 0174_review_spelling_index indexes inventory spellings for bounded Review reads.
REQUIRED_ICON = "beatneat/assets/beatneat-icon.svg"
WHEEL_PACKAGES = ("beatneat/", "mp3_cleaner/")
# Until 0.8.68, personal shortcuts need these exact paths in both distributions.
SHORTCUT_ICONS = (
    ("mp3-cleaner.ico", "beatneat.ico"),
    ("mp3-cleaner.svg", "beatneat-icon.svg"),
)


class _GitBlobReader:
    """One long-lived ``git cat-file --batch`` for every blob read (0.7.68).

    The verifier used to start one ``git cat-file -p`` per packaged file; on Windows each start
    costs 100-150 ms, so a run read ~1,000 files for minutes and the release tests passed the
    180 s per-test timeout under load. The batch reader returns the same bytes; a missing object
    is ``None`` as before, and anything but a blob falls back to ``git cat-file -p``.
    """

    def __init__(self) -> None:
        self._process: subprocess.Popen[bytes] | None = None

    def _start(self) -> subprocess.Popen[bytes]:
        if self._process is None or self._process.poll() is not None:
            self._process = subprocess.Popen(
                ["git", "cat-file", "--batch"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        return self._process

    def read(self, tree: str, path: str) -> bytes | None:
        if "\n" in path or "\n" in tree:
            return _git_blob_single(tree, path)
        process = self._start()
        assert process.stdin is not None and process.stdout is not None
        process.stdin.write(f"{tree}:{path}\n".encode())
        process.stdin.flush()
        header = process.stdout.readline().decode(errors="replace").rstrip("\n")
        parts = header.split()
        if len(parts) != 3 or not parts[2].isdigit():
            return None  # "<name> missing" / "ambiguous": git cat-file -p fails too
        data = process.stdout.read(int(parts[2]))
        process.stdout.read(1)  # the newline after each object
        return data if parts[1] == "blob" else _git_blob_single(tree, path)

    def close(self) -> None:
        if self._process is not None and self._process.poll() is None:
            assert self._process.stdin is not None
            self._process.stdin.close()
            self._process.wait(timeout=30)
        self._process = None


_BLOB_READER = _GitBlobReader()
atexit.register(_BLOB_READER.close)


def _git_blob_single(tree: str, path: str) -> bytes | None:
    result = subprocess.run(
        ["git", "cat-file", "-p", f"{tree}:{path}"],
        capture_output=True,
        check=False,
    )
    return result.stdout if result.returncode == 0 else None


def _git_blob(tree: str, path: str) -> bytes | None:
    return _BLOB_READER.read(tree, path)


def _git_blob_sha256(tree: str, path: str) -> bytes | None:
    data = _git_blob(tree, path)
    return hashlib.sha256(data).digest() if data is not None else None


def _lastfm_approval(module: ast.Module, name: str) -> bool:
    values = [
        statement.value
        for statement in module.body
        if isinstance(statement, ast.Assign)
        and len(statement.targets) == 1
        and isinstance(target := statement.targets[0], ast.Name)
        and target.id == name
    ]
    writes = sum(
        isinstance(node, ast.Name)
        and node.id == name
        and isinstance(node.ctx, (ast.Store, ast.Del))
        for node in ast.walk(module)
    )
    if (
        len(values) != 1
        or writes != 1
        or not isinstance(value := values[0], ast.Constant)
        or not isinstance(value.value, bool)
    ):
        raise ValueError(f"Last.fm {name} must be one literal boolean in the candidate tree")
    return value.value


def _verify_public_lastfm_hold(tree: str, tracked: set[str]) -> None:
    path = "src/beatneat/providers/lastfm_top_tags.py"
    if path not in tracked:
        return
    source = _git_blob(tree, path)
    if source is None:
        raise ValueError(f"Last.fm approval source is unreadable in tree {tree}")
    try:
        module = ast.parse(source, filename=path)
    except SyntaxError as exc:
        raise ValueError("Last.fm approval source is invalid") from exc
    attribution = _lastfm_approval(module, "_ATTRIBUTION_APPROVED")
    public_use = _lastfm_approval(module, "_PUBLIC_USE_APPROVED")
    if attribution and not public_use:
        raise ValueError(
            "Public builds must keep Last.fm genre evidence off until the owner approves "
            "public use and Last.fm provides written approval."
        )


def _git_tracked_paths(tree: str) -> set[str]:
    result = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", tree],
        capture_output=True,
        check=True,
        text=True,
    )
    return set(result.stdout.splitlines())


def _validate_archive_name(label: str, name: str) -> None:
    path = PurePosixPath(name)
    segments = name.split("/")
    if (
        not name
        or "\x00" in name
        or "\\" in name
        or name.startswith("/")
        or re.match(r"^[A-Za-z]:", name) is not None
        or any(segment in ("", ".", "..") for segment in segments)
        or path.as_posix() != name
    ):
        raise ValueError(f"{label}: unsafe archive member path: {name!r}")
    if any(fragment in name for fragment in FORBIDDEN_SUBSTRINGS):
        raise ValueError(f"{label}: forbidden archive member path: {name}")


def _wheel_members(wheel_path: Path) -> dict[str, bytes]:
    members: dict[str, bytes] = {}
    seen: set[str] = set()
    with zipfile.ZipFile(wheel_path) as archive:
        for info in archive.infolist():
            raw_name = info.orig_filename
            if raw_name != info.filename:
                raise ValueError(f"wheel: unsafe raw archive member path: {raw_name!r}")
            _validate_archive_name("wheel", raw_name)
            name = info.filename
            if name in seen:
                raise ValueError(f"wheel: duplicate archive member: {name}")
            seen.add(name)
            if info.is_dir() or name.endswith("/"):
                raise ValueError(f"wheel: explicit directory member is not allowed: {name}")
            if info.flag_bits & 0x1:
                raise ValueError(f"wheel: encrypted archive member is not allowed: {name}")
            member_type = stat.S_IFMT((info.external_attr >> 16) & 0xFFFF)
            if member_type not in (0, stat.S_IFREG):
                raise ValueError(f"wheel: non-regular archive member is not allowed: {name}")
            members[name] = archive.read(info)
    if not members:
        raise ValueError("wheel: archive contains no regular files")
    return members


def _sdist_members(sdist_path: Path) -> tuple[dict[str, bytes], set[str], str]:
    members: dict[str, bytes] = {}
    directories: set[str] = set()
    seen: set[str] = set()
    root_prefix: str | None = None
    with tarfile.open(sdist_path, "r:gz") as archive:
        for member in archive.getmembers():
            _validate_archive_name("sdist", member.name)
            parts = member.name.split("/", 1)
            if len(parts) != 2 or not all(parts):
                if member.isdir() and len(parts) == 1 and parts[0]:
                    current_root, relative = parts[0], ""
                else:
                    raise ValueError(f"sdist: member is outside one archive root: {member.name}")
            else:
                current_root, relative = parts
            if root_prefix is None:
                root_prefix = current_root
            elif current_root != root_prefix:
                raise ValueError(
                    f"sdist: multiple archive roots: {root_prefix!r} and {current_root!r}"
                )
            inventory_name = relative.rstrip("/")
            if inventory_name in seen:
                shown_name = inventory_name or current_root
                raise ValueError(f"sdist: duplicate archive member: {shown_name}")
            seen.add(inventory_name)
            if not relative:
                if not member.isdir():
                    raise ValueError(f"sdist: non-directory archive root: {member.name}")
                continue
            _validate_archive_name("sdist", relative)
            if member.isdir():
                directories.add(relative.rstrip("/"))
                continue
            if not member.isfile():
                raise ValueError(f"sdist: non-regular archive member is not allowed: {relative}")
            extracted = archive.extractfile(member)
            if extracted is None:
                raise ValueError(f"sdist: unable to read archive member: {member.name}")
            members[relative] = extracted.read()
    if root_prefix is None or not members:
        raise ValueError("sdist: archive contains no regular files")
    return members, directories, root_prefix


def _summarize_paths(paths: set[str]) -> str:
    ordered = sorted(paths)
    shown = ", ".join(ordered[:8])
    if len(ordered) > 8:
        shown += f", ... (+{len(ordered) - 8} more)"
    return shown


def _expected_parent_directories(paths: set[str]) -> set[str]:
    directories: set[str] = set()
    for name in paths:
        parent = PurePosixPath(name).parent
        while str(parent) != ".":
            directories.add(parent.as_posix())
            parent = parent.parent
    return directories


def _migration_count(names: set[str], migrations_dir: str) -> int:
    return sum(
        name.startswith(migrations_dir) and name.endswith(".py") and "__init__" not in name
        for name in names
    )


def _verify_archive(
    label: str,
    members: dict[str, bytes],
    tree: str,
    *,
    expected_names: set[str],
    path_prefix: str,
    git_prefix: str = "",
    migrations_dir: str,
    icon_path: str,
) -> list[str]:
    errors: list[str] = []
    scoped_names = {name for name in members if name.startswith(path_prefix)}
    missing = expected_names - scoped_names
    unexpected = scoped_names - expected_names
    if missing:
        errors.append(f"{label}: missing expected tracked files: {_summarize_paths(missing)}")
    if unexpected:
        errors.append(f"{label}: unexpected package files: {_summarize_paths(unexpected)}")

    for name in sorted(scoped_names & expected_names):
        git_relative = git_prefix + name[len(path_prefix) :]
        blob_hash = _git_blob_sha256(tree, git_relative)
        if blob_hash is None:
            errors.append(f"{label}: packaged file not tracked at {tree}: {git_relative}")
            continue
        if hashlib.sha256(members[name]).digest() != blob_hash:
            errors.append(f"{label}: byte mismatch vs exact tree blob: {git_relative}")

    expected_migrations = _migration_count(expected_names, migrations_dir)
    packaged_migrations = _migration_count(scoped_names, migrations_dir)
    if packaged_migrations != expected_migrations:
        errors.append(
            f"{label}: expected {expected_migrations} migrations, found {packaged_migrations}"
        )
    if icon_path not in scoped_names:
        errors.append(f"{label}: missing packaged icon {icon_path}")
    assets = PurePosixPath(icon_path).parent
    application = (assets / "acoustid-application.txt").as_posix()
    if application not in scoped_names:
        errors.append(f"{label}: missing packaged AcoustID application file {application}")
    for previous, current in SHORTCUT_ICONS:
        alias = (assets / previous).as_posix()
        icon = (assets / current).as_posix()
        if icon != icon_path and icon not in scoped_names:
            errors.append(f"{label}: missing packaged icon {icon}")
        if alias in scoped_names:
            errors.append(f"{label}: retired shortcut icon {alias}")
    return errors


def _project_metadata(
    tree: str,
) -> tuple[
    str,
    str,
    str,
    dict[str, str],
    str,
    tuple[str, ...],
    str,
    tuple[str, str],
    tuple[str, ...],
    tuple[str, ...],
]:
    raw = _git_blob(tree, "pyproject.toml")
    if raw is None:
        raise ValueError(f"project metadata is absent from tree {tree}")
    document = tomllib.loads(raw.decode("utf-8"))
    project = document.get("project")
    if not isinstance(project, dict):
        raise ValueError("pyproject.toml has no [project] table")
    name = project.get("name")
    version = project.get("version")
    summary = project.get("description")
    requires_python = project.get("requires-python")
    dependencies = project.get("dependencies")
    scripts = project.get("scripts")
    license_value = project.get("license")
    authors_value = project.get("authors")
    urls_value = project.get("urls")
    if (
        not isinstance(name, str)
        or not isinstance(version, str)
        or not isinstance(summary, str)
        or not isinstance(requires_python, str)
        or not isinstance(dependencies, list)
        or not all(isinstance(value, str) for value in dependencies)
        or not isinstance(scripts, dict)
        or not all(
            isinstance(key, str) and isinstance(value, str) for key, value in scripts.items()
        )
        or not _license_field(license_value)[0]
        or not isinstance(authors_value, list)
        or not all(
            isinstance(value, dict) and isinstance(value.get("name"), str)
            for value in authors_value
        )
        or not isinstance(urls_value, dict)
        or not all(
            isinstance(key, str) and isinstance(value, str) for key, value in urls_value.items()
        )
    ):
        raise ValueError("pyproject.toml project metadata is invalid")
    # Optional extras (e.g. 0.7.97's `speech`) are Requires-Dist entries with an `extra == "<name>"`
    # marker in the built metadata, plus one Provides-Extra header per extra.
    optional = project.get("optional-dependencies") or {}
    if not isinstance(optional, dict) or not all(
        isinstance(extra, str)
        and isinstance(values, list)
        and all(isinstance(value, str) for value in values)
        for extra, values in optional.items()
    ):
        raise ValueError("pyproject.toml optional-dependencies are invalid")
    dependencies = list(dependencies) + [
        f'{value}; extra == "{extra}"' for extra, values in optional.items() for value in values
    ]
    if scripts != {"beatneat": "beatneat.__main__:main"}:
        raise ValueError("Only the beatneat command can start the application")
    normalized = name.replace("-", "_")
    authors = tuple(str(value["name"]) for value in authors_value)
    project_urls = tuple(f"{key}, {value}" for key, value in urls_value.items())
    return (
        name,
        version,
        normalized,
        scripts,
        requires_python,
        tuple(dependencies),
        summary,
        _license_field(license_value),
        authors,
        project_urls,
    )


def _license_field(value: object) -> tuple[str, str]:
    """The metadata header a build writes for ``[project].license``: an SPDX expression (PEP 639,
    0.8.x: ``license = "GPL-3.0-or-later"``) is ``License-Expression``, a legacy table's text is
    ``License``; ``("", "")`` for anything else."""

    if isinstance(value, str) and value.strip():
        return ("License-Expression", value)
    if isinstance(value, dict) and isinstance(value.get("text"), str):
        return ("License", str(value["text"]))
    return ("", "")


def _canonical_requirements(
    label: str, requirements: list[str] | tuple[str, ...]
) -> tuple[list[str], list[str]]:
    canonical: list[str] = []
    errors: list[str] = []
    for value in requirements:
        try:
            parsed = Requirement(value)
        except InvalidRequirement as exc:
            errors.append(f"{label}: invalid requirement {value!r}: {exc}")
        else:
            canonical.append(str(parsed))
    return sorted(canonical), errors


def _verify_singleton_header(
    errors: list[str],
    label: str,
    metadata: Message,
    field: str,
    expected: str,
    *,
    case_insensitive: bool = False,
) -> None:
    values = [str(value) for value in metadata.get_all(field, [])]
    if len(values) != 1:
        errors.append(f"{label}: {field} must appear exactly once")
        return
    actual = values[0].casefold() if case_insensitive else values[0]
    required = expected.casefold() if case_insensitive else expected
    if actual != required:
        errors.append(f"{label}: {field} does not match the required value")


def _verify_core_metadata(
    label: str,
    data: bytes,
    *,
    project_name: str,
    version: str,
    requires_python: str,
    dependencies: tuple[str, ...],
    description: bytes,
    summary: str,
    license_field: tuple[str, str],
    authors: tuple[str, ...],
    project_urls: tuple[str, ...],
) -> list[str]:
    errors: list[str] = []
    metadata: Message = BytesParser(policy=policy.default).parsebytes(data)
    if metadata.defects:
        errors.append(f"{label}: malformed metadata: {metadata.defects!r}")
    _verify_singleton_header(errors, label, metadata, "Metadata-Version", "2.4")
    _verify_singleton_header(errors, label, metadata, "Name", project_name)
    _verify_singleton_header(errors, label, metadata, "Version", version)
    _verify_singleton_header(errors, label, metadata, "Summary", summary)
    _verify_singleton_header(errors, label, metadata, license_field[0], license_field[1])
    _verify_singleton_header(errors, label, metadata, "License-File", "LICENSE.md")
    _verify_singleton_header(errors, label, metadata, "Requires-Python", requires_python)
    actual_requirements, requirement_errors = _canonical_requirements(
        label, [str(value) for value in metadata.get_all("Requires-Dist", [])]
    )
    expected_requirements, project_requirement_errors = _canonical_requirements(
        "pyproject.toml", dependencies
    )
    errors.extend(requirement_errors)
    errors.extend(project_requirement_errors)
    if actual_requirements != expected_requirements:
        errors.append(f"{label}: Requires-Dist does not match pyproject.toml")
    expected_extras = sorted(
        {
            str(marker_extra)
            for value in dependencies
            for marker_extra in re.findall(r'extra == "([^"]+)"', value)
        }
    )
    actual_extras = sorted(str(value) for value in metadata.get_all("Provides-Extra", []))
    if actual_extras != expected_extras:
        errors.append(f"{label}: Provides-Extra headers do not match pyproject.toml")
    _verify_singleton_header(errors, label, metadata, "Description-Content-Type", "text/markdown")
    actual_authors = tuple(str(value) for value in metadata.get_all("Author", []))
    if actual_authors != authors:
        errors.append(f"{label}: Author headers do not match pyproject.toml")
    actual_project_urls = tuple(str(value) for value in metadata.get_all("Project-URL", []))
    if actual_project_urls != project_urls:
        errors.append(f"{label}: Project-URL headers do not match pyproject.toml")
    expected_header_counts = Counter(
        {
            "metadata-version": 1,
            "name": 1,
            "version": 1,
            "summary": 1,
            "project-url": len(project_urls),
            "author": len(authors),
            license_field[0].casefold(): 1,
            "license-file": 1,
            "requires-python": 1,
            "requires-dist": len(dependencies),
            "provides-extra": len(expected_extras),
            "description-content-type": 1,
        }
    )
    actual_header_counts = Counter(key.casefold() for key, _value in metadata.items())
    if actual_header_counts != expected_header_counts:
        errors.append(f"{label}: metadata header inventory does not match pyproject.toml")
    payload = metadata.get_payload(decode=True)
    normalized_description = description.replace(b"\r\n", b"\n")
    if not isinstance(payload, bytes) or payload.replace(b"\r\n", b"\n") != normalized_description:
        errors.append(f"{label}: long description does not match exact-tree README.md")
    return errors


def _verify_record(members: dict[str, bytes], record_path: str) -> list[str]:
    errors: list[str] = []
    try:
        rows = list(csv.reader(io.StringIO(members[record_path].decode("utf-8"), newline="")))
    except (KeyError, UnicodeDecodeError, csv.Error) as exc:
        return [f"wheel: invalid RECORD: {exc}"]

    records: dict[str, tuple[str, str]] = {}
    for row in rows:
        if len(row) != 3:
            errors.append("wheel: RECORD row must contain exactly three columns")
            continue
        name, digest, size = row
        if name in records:
            errors.append(f"wheel: duplicate RECORD row: {name}")
            continue
        records[name] = (digest, size)

    archive_names = set(members)
    record_names = set(records)
    missing = archive_names - record_names
    unexpected = record_names - archive_names
    if missing:
        errors.append(f"wheel: RECORD is missing members: {_summarize_paths(missing)}")
    if unexpected:
        errors.append(f"wheel: RECORD lists absent members: {_summarize_paths(unexpected)}")

    for name in sorted(archive_names & record_names):
        digest, size = records[name]
        if name == record_path:
            if digest or size:
                errors.append("wheel: RECORD's own hash and size must be empty")
            continue
        expected_digest = base64.urlsafe_b64encode(hashlib.sha256(members[name]).digest())
        expected_hash = "sha256=" + expected_digest.rstrip(b"=").decode("ascii")
        if digest != expected_hash:
            errors.append(f"wheel: RECORD hash mismatch: {name}")
        if size != str(len(members[name])):
            errors.append(f"wheel: RECORD size mismatch: {name}")
    return errors


def _verify_wheel_metadata(
    members: dict[str, bytes],
    tree: str,
    *,
    project_name: str,
    version: str,
    normalized_name: str,
    expected_entries: dict[str, str],
    requires_python: str,
    dependencies: tuple[str, ...],
    description: bytes,
    summary: str,
    license_field: tuple[str, str],
    authors: tuple[str, ...],
    project_urls: tuple[str, ...],
) -> list[str]:
    errors: list[str] = []
    dist_info = f"{normalized_name}-{version}.dist-info"
    metadata_path = f"{dist_info}/METADATA"
    wheel_path = f"{dist_info}/WHEEL"
    entry_points_path = f"{dist_info}/entry_points.txt"
    license_path = f"{dist_info}/licenses/LICENSE.md"
    record_path = f"{dist_info}/RECORD"
    required = {metadata_path, wheel_path, entry_points_path, license_path, record_path}
    missing = required - set(members)
    if missing:
        errors.append(f"wheel: missing distribution metadata: {_summarize_paths(missing)}")

    unknown_roots = {
        name
        for name in members
        if not name.startswith(WHEEL_PACKAGES) and not name.startswith(f"{dist_info}/")
    }
    if unknown_roots:
        errors.append(f"wheel: unexpected top-level members: {_summarize_paths(unknown_roots)}")
    unexpected_metadata = {
        name for name in members if name.startswith(f"{dist_info}/") and name not in required
    }
    if unexpected_metadata:
        errors.append(
            f"wheel: unexpected distribution metadata: {_summarize_paths(unexpected_metadata)}"
        )
    if missing:
        return errors

    errors += _verify_core_metadata(
        "wheel METADATA",
        members[metadata_path],
        project_name=project_name,
        version=version,
        requires_python=requires_python,
        dependencies=dependencies,
        description=description,
        summary=summary,
        license_field=license_field,
        authors=authors,
        project_urls=project_urls,
    )

    wheel_metadata: Message = BytesParser(policy=policy.default).parsebytes(members[wheel_path])
    if wheel_metadata.defects:
        errors.append(f"wheel WHEEL: malformed metadata: {wheel_metadata.defects!r}")
    _verify_singleton_header(errors, "wheel WHEEL", wheel_metadata, "Wheel-Version", "1.0")
    _verify_singleton_header(
        errors,
        "wheel WHEEL",
        wheel_metadata,
        "Root-Is-Purelib",
        "true",
        case_insensitive=True,
    )
    if [str(value) for value in wheel_metadata.get_all("Tag", [])] != ["py3-none-any"]:
        errors.append("wheel: WHEEL tags must be exactly py3-none-any")
    generators = [str(value) for value in wheel_metadata.get_all("Generator", [])]
    if len(generators) != 1 or not generators[0].strip():
        errors.append("wheel WHEEL: Generator must appear exactly once and be nonempty")
    expected_wheel_headers = Counter(
        {"wheel-version": 1, "generator": 1, "root-is-purelib": 1, "tag": 1}
    )
    actual_wheel_headers = Counter(key.casefold() for key, _value in wheel_metadata.items())
    if actual_wheel_headers != expected_wheel_headers:
        errors.append("wheel: WHEEL header inventory is not exact")
    wheel_body = wheel_metadata.get_payload(decode=True)
    if wheel_body not in (None, b""):
        errors.append("wheel: WHEEL body must be empty")

    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    try:
        parser.read_string(members[entry_points_path].decode("utf-8"))
        sections = parser.sections()
        entries = dict(parser.items("console_scripts"))
    except (UnicodeDecodeError, configparser.Error, KeyError) as exc:
        errors.append(f"wheel: invalid console entry-point metadata: {exc}")
    else:
        if sections != ["console_scripts"] or entries != expected_entries:
            errors.append("wheel: entry-point table does not exactly match pyproject.toml")

    expected_license = _git_blob(tree, "LICENSE.md")
    if expected_license is None or members[license_path] != expected_license:
        errors.append("wheel: license bytes do not match exact-tree LICENSE.md")

    errors += _verify_record(members, record_path)
    return errors


def _verify_sdist_metadata(
    members: dict[str, bytes],
    *,
    project_name: str,
    version: str,
    requires_python: str,
    dependencies: tuple[str, ...],
    description: bytes,
    summary: str,
    license_field: tuple[str, str],
    authors: tuple[str, ...],
    project_urls: tuple[str, ...],
) -> list[str]:
    if "PKG-INFO" not in members:
        return ["sdist: missing required PKG-INFO"]
    return _verify_core_metadata(
        "sdist PKG-INFO",
        members["PKG-INFO"],
        project_name=project_name,
        version=version,
        requires_python=requires_python,
        dependencies=dependencies,
        description=description,
        summary=summary,
        license_field=license_field,
        authors=authors,
        project_urls=project_urls,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tree", required=True, help="Git tree-ish to verify archives against")
    parser.add_argument("--wheel", required=True, type=Path)
    parser.add_argument("--sdist", required=True, type=Path)
    parser.add_argument(
        "--public", action="store_true", help="Verify approval for public distribution"
    )
    args = parser.parse_args()

    try:
        tree = subprocess.run(
            ["git", "rev-parse", f"{args.tree}^{{tree}}"],
            capture_output=True,
            check=True,
            text=True,
        ).stdout.strip()
        tracked = _git_tracked_paths(tree)
        if args.public:
            _verify_public_lastfm_hold(tree, tracked)
        (
            project_name,
            version,
            normalized_name,
            expected_entries,
            requires_python,
            dependencies,
            summary,
            license_field,
            authors,
            project_urls,
        ) = _project_metadata(tree)
        description = _git_blob(tree, "README.md")
        if description is None:
            raise ValueError(f"README.md is absent from tree {tree}")
        wheel_members = _wheel_members(args.wheel)
        sdist_members, sdist_directories, sdist_root = _sdist_members(args.sdist)
    except (
        OSError,
        UnicodeDecodeError,
        ValueError,
        subprocess.CalledProcessError,
        tarfile.TarError,
        tomllib.TOMLDecodeError,
        zipfile.BadZipFile,
    ) as exc:
        print(f"FAIL: unable to inspect release artifacts: {exc}", file=sys.stderr)
        return 1

    expected_wheel = {
        path.removeprefix("src/")
        for path in tracked
        if path.startswith("src/") and path.removeprefix("src/").startswith(WHEEL_PACKAGES)
    }
    expected_sdist = {
        path
        for path in tracked
        if path not in SDIST_EXCLUDED_PATHS and not path.startswith(SDIST_EXCLUDED_PREFIXES)
    }
    sdist_source_members = {
        name: data for name, data in sdist_members.items() if name != "PKG-INFO"
    }
    expected_wheel_name = f"{normalized_name}-{version}-py3-none-any.whl"
    expected_sdist_name = f"{normalized_name}-{version}.tar.gz"
    errors: list[str] = []
    if args.wheel.name != expected_wheel_name:
        errors.append(f"wheel: filename must be exactly {expected_wheel_name}")
    if args.sdist.name != expected_sdist_name:
        errors.append(f"sdist: filename must be exactly {expected_sdist_name}")
    if sdist_root != f"{normalized_name}-{version}":
        errors.append(
            f"sdist: archive root must be exactly {normalized_name}-{version}, found {sdist_root}"
        )
    allowed_sdist_directories = _expected_parent_directories(expected_sdist | {"PKG-INFO"})
    unexpected_directories = sdist_directories - allowed_sdist_directories
    if unexpected_directories:
        errors.append(
            f"sdist: unexpected directory members: {_summarize_paths(unexpected_directories)}"
        )
    errors += _verify_archive(
        "wheel",
        {name: data for name, data in wheel_members.items() if name.startswith(WHEEL_PACKAGES)},
        tree,
        expected_names=expected_wheel,
        path_prefix="",
        git_prefix="src/",
        migrations_dir="beatneat/db/migrations/versions/",
        icon_path=REQUIRED_ICON,
    )
    errors += _verify_wheel_metadata(
        wheel_members,
        tree,
        project_name=project_name,
        version=version,
        normalized_name=normalized_name,
        expected_entries=expected_entries,
        requires_python=requires_python,
        dependencies=dependencies,
        description=description,
        summary=summary,
        license_field=license_field,
        authors=authors,
        project_urls=project_urls,
    )
    errors += _verify_archive(
        "sdist",
        sdist_source_members,
        tree,
        expected_names=expected_sdist,
        path_prefix="",
        migrations_dir="src/beatneat/db/migrations/versions/",
        icon_path=f"src/{REQUIRED_ICON}",
    )
    errors += _verify_sdist_metadata(
        sdist_members,
        project_name=project_name,
        version=version,
        requires_python=requires_python,
        dependencies=dependencies,
        description=description,
        summary=summary,
        license_field=license_field,
        authors=authors,
        project_urls=project_urls,
    )

    if errors:
        for error in errors:
            print(f"FAIL: {error}", file=sys.stderr)
        return 1

    print(f"OK: complete wheel/sdist sources and generated metadata are verified for tree {tree}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
