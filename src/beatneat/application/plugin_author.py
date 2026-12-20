"""For plugin authors and the reviewer: the plugin check and the package builder.

* :func:`template_files` collects a plugin folder laid out as the example templates are
  (``plugin.toml``, ``README.md``, ``LICENSE.txt``, ``CHANGELOG.md``, ``src/``, ``tests/``),
  leaving out caches; :func:`pack` builds a ``.mp3cplugin`` from it and a built component: the
  files, ``FILES`` over them and the author's signature (a signer callable, for example
  ``SigningKeys.signature("author", ...)``). The zip is the same bytes for the same files.
* :func:`check_folder` and :func:`check_package` are ``beatneat plugin check``: the layout,
  the manifest, the README (what it does, what it sends where, and each permission named), the
  changelog's version, the licence, the package rules and, with a component, what it needs of
  Memory per plugin and a contract run in WebAssembly alone (``initialize``, one batch of
  synthetic tracks per contribution with its default options, ``finish``), every answer read as
  strictly as the app reads it. The check never runs a plugin's Python itself.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from beatneat.application.plugin_packages import memory_needs, package_from_bytes, read_package
from beatneat.domain.plugin_manifest import (
    PROPOSABLE_FIELDS,
    PluginManifest,
    PluginManifestError,
    grants_from_keys,
    parse_manifest,
)
from beatneat.domain.plugin_outputs import (
    evidence_from_document,
    finding_from_document,
    report_page_from_document,
    validate_options,
)
from beatneat.domain.plugin_package import (
    COMPONENT_NAME,
    FILES_NAME,
    MANIFEST_NAME,
    SIGNATURE_NAME,
    FileRecord,
    PackageEntry,
    PluginPackageError,
    check_entries,
    render_files,
)
from beatneat.domain.plugin_proposals import (
    PluginProposalRefused,
    check_proposal,
    proposal_from_document,
)

REQUIRED_FILES: Final = ("plugin.toml", "README.md", "LICENSE.txt", "CHANGELOG.md")
README_SECTIONS: Final = ("What it does", "What it sends where", "Permissions")
_SKIPPED_PARTS: Final = frozenset({"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"})
_SKIPPED_SUFFIXES: Final = (".pyc", ".pyo")
# A fixed time for every zip entry, so the same files make the same package.
_ZIP_TIME: Final = (2026, 1, 1, 0, 0, 0)
Signer = Callable[[bytes], bytes]


class PluginCheckError(ValueError):
    """A folder or package the check cannot read at all."""


def template_files(folder: Path) -> dict[str, bytes]:
    """A plugin folder's files by package path, caches and compiled files left out."""

    if not (folder / MANIFEST_NAME).is_file():
        raise PluginCheckError(f"{folder} holds no {MANIFEST_NAME}.")
    files: dict[str, bytes] = {}
    for path in sorted(folder.rglob("*")):
        relative = path.relative_to(folder)
        if any(part in _SKIPPED_PARTS or part.startswith(".") for part in relative.parts):
            continue
        if path.is_dir() or path.suffix in _SKIPPED_SUFFIXES:
            continue
        if relative.as_posix() in (FILES_NAME, SIGNATURE_NAME, COMPONENT_NAME):
            continue
        files[relative.as_posix()] = path.read_bytes()
    return files


def pack(folder: Path, component: bytes, output: Path, signer: Signer) -> dict[str, Any]:
    """Build the signed package of ``folder`` with ``component``; its digests."""

    contents = template_files(folder)
    contents[COMPONENT_NAME] = component
    records = [
        FileRecord(name, len(body), hashlib.sha256(body).hexdigest())
        for name, body in contents.items()
    ]
    files_bytes = render_files(records).encode("utf-8")
    contents[FILES_NAME] = files_bytes
    contents[SIGNATURE_NAME] = signer(files_bytes)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in sorted(contents):
            info = zipfile.ZipInfo(name, date_time=_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, contents[name])
    data = buffer.getvalue()
    package_from_bytes(data, source=output)  # every package rule, before it is written
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(data)
    return {
        "package": str(output),
        "package_sha256": hashlib.sha256(data).hexdigest(),
        "component_sha256": hashlib.sha256(component).hexdigest(),
        "files_sha256": hashlib.sha256(files_bytes).hexdigest(),
        "files": len(records),
        "size_bytes": len(data),
    }


@dataclass(slots=True)
class CheckReport:
    """What the check found: problems refuse the plugin, warnings do not."""

    manifest: PluginManifest | None = None
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    component: dict[str, Any] | None = None
    contract: list[dict[str, Any]] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.problems

    def document(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "plugin": None
            if self.manifest is None
            else {"id": self.manifest.id, "version": self.manifest.version},
            "problems": list(self.problems),
            "warnings": list(self.warnings),
            "component": self.component,
            "contract": list(self.contract),
        }


def _section(readme: str, title: str) -> str | None:
    match = re.search(rf"^##\s+{re.escape(title)}[^\n]*\n(.*?)(?=^##\s|\Z)", readme, re.M | re.S)
    return None if match is None else match.group(1)


def _permission_words(manifest: PluginManifest) -> list[str]:
    permissions = manifest.permissions
    words = ["Read library metadata"]
    if permissions.read_audio:
        words.append("Read audio")
    words += [f"Network: `{host}`" for host in permissions.network]
    words += [f"Propose changes to {PROPOSABLE_FIELDS[name]}" for name in permissions.propose_tags]
    if permissions.propose_covers:
        words.append("Propose covers")
    if permissions.write_reports:
        words.append("Write reports")
    return words


def _check_documents(files: Mapping[str, bytes], report: CheckReport) -> None:
    for name in REQUIRED_FILES:
        if name not in files:
            report.problems.append(f"The plugin has no {name}.")
    if not any(name.startswith("src/") and name.endswith(".py") for name in files):
        report.problems.append("The plugin has no source in src/.")
    if not any(name.startswith("tests/") and name.endswith(".py") for name in files):
        report.problems.append("The plugin has no tests in tests/.")
    try:
        report.manifest = parse_manifest(files.get(MANIFEST_NAME, b"").decode("utf-8"))
    except (PluginManifestError, UnicodeDecodeError) as exc:
        report.problems.append(f"The manifest is refused: {exc}")
        return
    manifest = report.manifest
    readme = files.get("README.md", b"").decode("utf-8", errors="replace")
    for title in README_SECTIONS:
        if _section(readme, title) is None:
            report.problems.append(f"The README has no section {title}.")
    sends = _section(readme, "What it sends where") or ""
    for host in manifest.permissions.network:
        if host not in sends:
            report.problems.append(f"The README does not say what it sends to {host}.")
    permissions = _section(readme, "Permissions") or ""
    for words in _permission_words(manifest):
        if words not in permissions:
            report.problems.append(f"The README's Permissions do not explain {words}.")
    changelog = files.get("CHANGELOG.md", b"").decode("utf-8", errors="replace")
    if f"## {manifest.version}" not in changelog:
        report.problems.append(f"The changelog has no entry for version {manifest.version}.")
    licence = files.get("LICENSE.txt", b"").decode("utf-8", errors="replace")
    if manifest.license == "MIT" and "MIT License" not in licence:
        report.problems.append("The manifest names MIT, and LICENSE.txt is not the MIT licence.")


def _check_rules(files: Mapping[str, bytes], report: CheckReport) -> None:
    entries = [PackageEntry(name, len(body), len(body), method=0) for name, body in files.items()]
    for name in (FILES_NAME, SIGNATURE_NAME, COMPONENT_NAME):
        if name not in files:
            entries.append(PackageEntry(name, 1, 1, method=0))
    try:
        check_entries(entries)
    except PluginPackageError as exc:
        report.problems.append(str(exc))


class _CheckServices:
    """The host for a contract run: no network ever, a store in memory, logs kept."""

    def __init__(self) -> None:
        self.store: dict[str, Any] = {}
        self.asked: list[str] = []

    def answer(self, frame: str) -> str:
        import json

        try:
            request = json.loads(frame)
        except ValueError:
            return '{"type":"refused","reason":"A frame is not valid JSON."}'
        kind = request.get("type") if isinstance(request, dict) else None
        self.asked.append(str(kind))
        if kind == "fetch":
            return '{"type":"failed","reason":"The check makes no requests."}'
        if kind == "store_get":
            return json.dumps({"type": "value", "value": self.store.get(str(request.get("key")))})
        if kind == "store_set":
            self.store[str(request.get("key"))] = request.get("value")
        return '{"type":"ok"}'


_SYNTHETIC: Final = (
    {
        "title": "THE LONG ROAD HOME",
        "artist": "Invented Artist",
        "album": "Invented Album",
        "album_artist": "Invented Artist",
        "track": 1,
        "track_total": 2,
        "composer": "Ann Vale",
    },
    {
        "title": "notes from a quiet harbour",
        "artist": "Invented Artist",
        "album": "Invented Album",
        "album_artist": "Invented Artist",
        "track": 2,
        "track_total": 2,
    },
)


def _contract(
    component: bytes, manifest: PluginManifest, report: CheckReport, memory_mb: int
) -> None:
    """Run the component once per contribution in WebAssembly alone, reading every answer as
    strictly as the app does."""

    from beatneat.application.plugin_runtime import (
        PluginBatchFailed,
        PluginRuntimeUnavailable,
        RuntimeLimits,
        RuntimePlugin,
        TrackView,
    )
    from beatneat.application.plugin_wasm import WasmSession, wasmtime_module

    if wasmtime_module() is None:
        report.warnings.append(
            "The component was not run: the plugins add-on (wasmtime) is not installed."
        )
        return
    requested = manifest.permissions
    grants = grants_from_keys(
        [f"library_metadata:{requested.library_metadata}"]
        + [f"propose_tags:{name}" for name in requested.propose_tags]
        + (["write_reports"] if requested.write_reports else [])
    )
    plugin = RuntimePlugin(
        id=manifest.id,
        version=manifest.version,
        folder=Path("."),
        component_sha256=hashlib.sha256(component).hexdigest(),
        manifest=manifest,
        grants=grants,
    )
    services = _CheckServices()
    # The check compiles in this process (the author's own command), with the plugin host's
    # compile-thread cap (plugin_process.COMPILE_THREADS): it holds when this is the process's
    # first compile, as it is for ``beatneat plugin check``. The check runs no sandbox; the
    # app runs a plugin only in the bounded plugin-host child.
    from beatneat.application.plugin_process import COMPILE_THREADS

    os.environ["RAYON_NUM_THREADS"] = str(COMPILE_THREADS)
    try:
        session = WasmSession(
            component, plugin, RuntimeLimits(batch_seconds=60, memory_mb=memory_mb), services
        )
    except (PluginBatchFailed, PluginRuntimeUnavailable) as exc:
        report.problems.append(f"The component does not start: {exc}")
        return
    try:
        for contribution in manifest.contributions:
            outcome: dict[str, Any] = {"contribution": contribution.key, "kind": contribution.kind}
            report.contract.append(outcome)
            views = [
                TrackView(f"t{index}", dict(values)) for index, values in enumerate(_SYNTHETIC, 1)
            ]
            options = validate_options(contribution, None)
            context = {"run": "check", "batch": {"index": 1, "count": 1}}
            if contribution.batch == "album":
                context["album"] = {"tracks": len(views), "part": 1, "parts": 1}
            try:
                output = session.run_batch(contribution.key, views, options, None, context)
                finished = session.finish(
                    contribution.key, None, {"run": "check", "options": options, "page": 1}
                )
            except PluginBatchFailed as exc:
                report.problems.append(
                    f"{contribution.name}: the component failed ({exc.kind}): {exc.reason}"
                )
                continue
            refs = {view.ref for view in views}
            refused: list[str] = []
            for document in output.proposals:
                try:
                    proposal = proposal_from_document(document)
                    check_proposal(
                        proposal,
                        allowed_fields=set(contribution.proposes),
                        hosts=requested.network,
                    )
                except PluginProposalRefused as exc:
                    refused.append(f"proposal: {exc}")
            for document in output.findings:
                try:
                    finding_from_document(document, tracks=refs)
                except PluginProposalRefused as exc:
                    refused.append(f"finding: {exc}")
            for document in output.evidence:
                try:
                    evidence_from_document(document, tracks=refs, hosts=requested.network)
                except PluginProposalRefused as exc:
                    refused.append(f"evidence: {exc}")
            if contribution.kind == "report":
                if finished.report is None:
                    refused.append("report: it sends no table when it finishes")
                else:
                    try:
                        page = report_page_from_document(finished.report)
                        outcome["columns"] = len(page.columns)
                        outcome["rows"] = len(page.rows)
                    except PluginProposalRefused as exc:
                        refused.append(f"report: {exc}")
            if contribution.kind == "report" and output.proposals:
                refused.append("report: a report proposes nothing")
            outcome.update(
                proposals=len(output.proposals),
                findings=len(output.findings),
                evidence=len(output.evidence),
                refused=refused,
            )
            report.problems += [f"{contribution.name}: {reason}" for reason in refused]
    finally:
        session.close()


def _check_component(
    component: bytes | None, manifest: PluginManifest | None, memory_mb: int, report: CheckReport
) -> None:
    if component is None:
        report.warnings.append(
            "No component was given, so it was not run (build it, then check with it)."
        )
        return
    memory = memory_needs(component, memory_mb)
    report.component = {
        "sha256": hashlib.sha256(component).hexdigest(),
        "size_bytes": len(component),
        "memory": memory,
    }
    if memory["warning"]:
        report.warnings.append(str(memory["warning"]))
    if memory["fits"] is False:
        report.warnings.append(
            "The component was not run: it cannot start with this Memory per plugin."
        )
    elif manifest is not None and not report.problems:
        _contract(component, manifest, report, memory_mb)


def check_folder(
    folder: Path, component: bytes | None = None, *, memory_mb: int = 512
) -> CheckReport:
    """``beatneat plugin check`` of a plugin folder (and its built component)."""

    report = CheckReport()
    files = template_files(folder)
    _check_documents(files, report)
    _check_rules(files, report)
    _check_component(component, report.manifest, memory_mb, report)
    return report


def check_package(path: Path, *, memory_mb: int = 512) -> CheckReport:
    """``beatneat plugin check`` of a ``.mp3cplugin`` package (its own component)."""

    report = CheckReport()
    try:
        package = read_package(path)
    except PluginPackageError as exc:
        report.problems.append(str(exc))
        return report
    files = {
        name: body
        for name, body in package.contents.items()
        if name not in (FILES_NAME, SIGNATURE_NAME, COMPONENT_NAME)
    }
    _check_documents(files, report)
    _check_component(package.contents.get(COMPONENT_NAME), report.manifest, memory_mb, report)
    return report


__all__ = [
    "README_SECTIONS",
    "REQUIRED_FILES",
    "CheckReport",
    "PluginCheckError",
    "check_folder",
    "check_package",
    "pack",
    "template_files",
]
