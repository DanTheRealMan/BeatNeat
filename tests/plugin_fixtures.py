"""Synthetic plugin packages, keys and reviewed lists for the plugin tests (plugins that propose).

Every key here is generated at test time (TEST ONLY; nothing is stored). A package is built in
memory as the author tools would: the files, ``FILES`` over them, the author's Ed25519
signature over ``FILES``; the reviewed list names it with its SHA-256 and is signed by a test
reviewer key. The component is a few placeholder bytes, never run; the components the host's
tests run are in ``tests/plugin_components``.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from beatneat.application.plugin_trust import TrustAuthority, key_id
from beatneat.domain.plugin_package import FileRecord, render_files

COMPONENT = b"\x00asm\x0d\x00\x01\x00 synthetic component, never run"


def manifest_text(
    *,
    plugin_id: str = "example-tag-tidy",
    name: str = "Example Tag Tidy",
    version: str = "1.2.0",
    permissions: str | None = None,
    contributions: str | None = None,
    extra: str = "",
) -> str:
    """A valid ``plugin.toml`` (the design's example), with parts replaced."""

    permissions = (
        permissions
        if permissions is not None
        else (
            'library_metadata = "tags"\npropose_tags = ["title"]\nwrite_reports = true\n'
            "network = []\n"
        )
    )
    contributions = (
        contributions
        if contributions is not None
        else (
            '[[contributions]]\nkind = "check"\nkey = "title-spacing"\n'
            'name = "Titles with doubled spaces"\nentry = "title-spacing"\n'
            'proposes = ["title"]\n'
        )
    )
    return (
        "schema = 1\n"
        f'id = "{plugin_id}"\n'
        f'name = "{name}"\n'
        f'version = "{version}"\n'
        'api = ">=1.0,<2.0"\n'
        'runtime = "wasm-component"\n'
        'world = "mp3-cleaner:plugin@1.0.0"\n'
        'summary = "Finds doubled spaces in titles and proposes tidy titles."\n'
        'author = { name = "Example Author", contact = "https://plugins.example.org/tag-tidy" }\n'
        'license = "MIT"\n'
        f"{extra}"
        "\n[permissions]\n"
        f"{permissions}"
        "\n"
        f"{contributions}"
    )


def expected_runtime() -> dict[str, Any]:
    """What a plugin listing reports about this computer's runtime (the plugin-host process)."""

    from beatneat.application.plugin_process import ProcessRuntime

    return ProcessRuntime().availability().document()


def public_bytes(key: Ed25519PrivateKey) -> bytes:
    return key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


def signature_document(key: Ed25519PrivateKey, message: bytes) -> bytes:
    return json.dumps(
        {
            "schema": 1,
            "algorithm": "ed25519",
            "key_id": key_id(public_bytes(key)),
            "signature": base64.b64encode(key.sign(message)).decode("ascii"),
        }
    ).encode("utf-8")


@dataclass(frozen=True, slots=True)
class BuiltPackage:
    path: Path
    sha256: str
    component_sha256: str
    files_bytes: bytes
    manifest: str
    author: Ed25519PrivateKey


def build_package(
    folder: Path,
    author: Ed25519PrivateKey,
    *,
    manifest: str | None = None,
    files: Mapping[str, bytes] | None = None,
    name: str | None = None,
    tamper: Mapping[str, bytes] | None = None,
    extra_entries: Mapping[str, bytes] | None = None,
) -> BuiltPackage:
    """A signed ``.mp3cplugin`` in ``folder``; ``tamper`` replaces files after signing."""

    manifest = manifest if manifest is not None else manifest_text()
    contents: dict[str, bytes] = {
        "plugin.toml": manifest.encode("utf-8"),
        "plugin.wasm": COMPONENT,
        "README.md": b"# Example Tag Tidy\n\nSynthetic test plugin.\n",
        "LICENSE.txt": b"MIT\n",
        "src/example_tag_tidy/__init__.py": b"# synthetic source\n",
    }
    contents.update(files or {})
    records = [
        FileRecord(path, len(body), hashlib.sha256(body).hexdigest())
        for path, body in contents.items()
    ]
    files_bytes = render_files(records).encode("utf-8")
    contents["FILES"] = files_bytes
    contents["signature.json"] = signature_document(author, files_bytes)
    contents.update(tamper or {})
    contents.update(extra_entries or {})
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path, body in sorted(contents.items()):
            archive.writestr(path, body)
    data = buffer.getvalue()
    plugin_id = manifest.split('id = "', 1)[1].split('"', 1)[0]
    version = manifest.split('version = "', 1)[1].split('"', 1)[0]
    path = folder / (name or f"{plugin_id}-{version}.mp3cplugin")
    path.write_bytes(data)
    return BuiltPackage(
        path=path,
        sha256=hashlib.sha256(data).hexdigest(),
        component_sha256=hashlib.sha256(contents["plugin.wasm"]).hexdigest(),
        files_bytes=files_bytes,
        manifest=manifest,
        author=author,
    )


def reviewed_entry(
    package: BuiltPackage,
    *,
    plugin_id: str = "example-tag-tidy",
    version: str = "1.2.0",
    permissions: Mapping[str, Any] | None = None,
    approval: str = "one_at_a_time",
    limits: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    author = public_bytes(package.author)
    return {
        "id": plugin_id,
        "version": version,
        "package_sha256": package.sha256,
        "component_sha256": package.component_sha256,
        "author_key_id": key_id(author),
        "author_public_key": base64.b64encode(author).decode("ascii"),
        "permissions": dict(
            permissions
            or {
                "library_metadata": "tags",
                "propose_tags": ["title"],
                "write_reports": True,
                "network": [],
            }
        ),
        "approval": approval,
        "limits": dict(limits or {}),
    }


@dataclass(slots=True)
class Reviewer:
    """A test reviewer key and the reviewed list it signs."""

    key: Ed25519PrivateKey = field(default_factory=Ed25519PrivateKey.generate)
    entries: list[dict[str, Any]] = field(default_factory=list)
    revoked: list[dict[str, Any]] = field(default_factory=list)
    sequence: int = 1

    def document(self) -> tuple[bytes, bytes]:
        data = json.dumps(
            {
                "schema": 1,
                "sequence": self.sequence,
                "issued": "2026-11-27",
                "plugins": self.entries,
                "revoked": self.revoked,
            }
        ).encode("utf-8")
        return data, signature_document(self.key, data)

    def authority(self) -> TrustAuthority:
        return TrustAuthority(
            keys={key_id(public_bytes(self.key)): public_bytes(self.key)},
            source=self.document,
        )


def trust_for(*plugins: Any) -> TrustAuthority:
    """A test reviewer's signed list naming each installed record in ``plugins`` (its package,
    its reviewed component and its permissions), so a batch admits it (TEST ONLY)."""

    reviewer = Reviewer()
    public = public_bytes(Ed25519PrivateKey.generate())
    for plugin in plugins:
        if plugin.author_key_id:
            raise ValueError("trust_for lists records that name no author key")
        reviewed = dict(plugin.reviewed or {})
        reviewer.entries.append(
            {
                "id": plugin.id,
                "version": plugin.version,
                "package_sha256": plugin.package_sha256,
                "component_sha256": str(reviewed.get("component_sha256") or "b" * 64),
                "author_key_id": key_id(public),
                "author_public_key": base64.b64encode(public).decode("ascii"),
                "permissions": dict(reviewed.get("permissions") or {}),
            }
        )
    return reviewer.authority()


__all__ = [
    "COMPONENT",
    "BuiltPackage",
    "Reviewer",
    "build_package",
    "expected_runtime",
    "manifest_text",
    "public_bytes",
    "reviewed_entry",
    "signature_document",
    "trust_for",
]
