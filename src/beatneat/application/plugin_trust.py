"""Signatures and the reviewed list: who may say a plugin is safe to install (plugins that propose).

Two signatures guard every package:

* the **author** signs the exact bytes of the package's ``FILES`` with Ed25519
  (``signature.json``: the key id and the signature);
* the **reviewer** signs the **reviewed list**: for each reviewed plugin
  version its id, version, package SHA-256, component SHA-256, author key id and public key, the
  permissions and hosts reviewed, its approval policy and its own limits, and any revocations.

In version 1 only the reviewed list establishes trust: an
author's key is trusted for exactly the package versions the list names. The app pins the
reviewer's public keys (:data:`REVIEWER_KEYS`, one kept offline); the list ships inside every
release. This build ships no reviewer key and no list yet, so every install of a signed package
is refused with a plain reason until the reviewer creates the keys and signs the first list; tests
supply their own keys, generated at test time.

Verification uses Ed25519 from ``cryptography``. It is imported only when a signature is
checked; when it is missing every check fails closed with a plain message.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Literal

from beatneat.domain.plugin_manifest import (
    PluginManifestError,
    PluginPermissions,
    permissions_from_document,
    shown_text,
    version_key,
)
from beatneat.domain.plugin_provider import valid_plugin_id

SIGNATURE_SCHEMA: Final = 1
REVIEWED_LIST_SCHEMA: Final = 1
ALGORITHM: Final = "ed25519"
# Trust in version 1 comes from the reviewed list alone; a "trusted author" level (an author
# key the reviewer trusts for every version) is a later choice and would join here.
TRUST_LEVELS: Final[tuple[str, ...]] = ("reviewed_list",)
# The reviewer's pinned public keys, by key id. Empty until the reviewer creates them; the
# reviewed list and its signature then ship in ``assets/plugins``.
REVIEWER_KEYS: Final[Mapping[str, bytes]] = {}
SHIPPED_LIST: Final = Path(__file__).resolve().parents[1] / "assets" / "plugins" / "reviewed.json"
SHIPPED_SIGNATURE: Final = SHIPPED_LIST.with_suffix(".json.sig")
MAX_LIST_BYTES: Final = 1024 * 1024
MAX_SIGNATURE_BYTES: Final = 4096
_HEX32: Final = re.compile(r"^[0-9a-f]{32}$")
_HEX64: Final = re.compile(r"^[0-9a-f]{64}$")


class PluginTrustError(ValueError):
    """A signature, a reviewed list or a package the trust rules refuse, in plain words."""


def key_id(public_key: bytes) -> str:
    """A public key's id: the first 16 bytes of its SHA-256, in hexadecimal."""

    return hashlib.sha256(public_key).hexdigest()[:32]


def verify_signature(public_key: bytes, signature: bytes, message: bytes) -> bool:
    """Whether ``signature`` is ``public_key``'s Ed25519 signature of ``message``."""

    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError as exc:  # fail closed without the library
        raise PluginTrustError(
            "Plugin signatures cannot be checked: the cryptography package is missing."
        ) from exc
    if len(public_key) != 32 or len(signature) != 64:
        return False
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(signature, message)
    except InvalidSignature:
        return False
    return True


def _base64(value: object, what: str, length: int) -> bytes:
    if not isinstance(value, str) or len(value) > 200:
        raise PluginTrustError(f"{what} is unreadable.")
    try:
        decoded = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise PluginTrustError(f"{what} is unreadable.") from exc
    if len(decoded) != length:
        raise PluginTrustError(f"{what} is unreadable.")
    return decoded


@dataclass(frozen=True, slots=True)
class DetachedSignature:
    """``signature.json`` or a reviewed list's signature: the key id and the signature."""

    key_id: str
    signature: bytes


def parse_signature(data: bytes) -> DetachedSignature:
    """A detached signature document, read strictly."""

    if len(data) > MAX_SIGNATURE_BYTES:
        raise PluginTrustError("The signature is unreadable.")
    try:
        document = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PluginTrustError("The signature is unreadable.") from exc
    if (
        not isinstance(document, dict)
        or set(document) != {"schema", "algorithm", "key_id", "signature"}
        or document["schema"] != SIGNATURE_SCHEMA
        or document["algorithm"] != ALGORITHM
        or not isinstance(document["key_id"], str)
        or _HEX32.fullmatch(document["key_id"]) is None
    ):
        raise PluginTrustError("The signature is not an Ed25519 signature this version reads.")
    return DetachedSignature(
        document["key_id"], _base64(document["signature"], "The signature", 64)
    )


@dataclass(frozen=True, slots=True)
class ReviewedPlugin:
    """One reviewed plugin version on the reviewed list."""

    id: str
    version: str
    package_sha256: str
    component_sha256: str
    author_key_id: str
    author_public_key: bytes
    permissions: PluginPermissions
    approval: Literal["one_at_a_time", "also_in_bulk"] = "one_at_a_time"
    # The list can require the OS sandbox as well as WebAssembly for this plugin.
    require_os_layer: bool = False
    limits: Mapping[str, int] = field(default_factory=dict)

    def document(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "version": self.version,
            "package_sha256": self.package_sha256,
            "component_sha256": self.component_sha256,
            "author_key_id": self.author_key_id,
            "permissions": self.permissions.document(),
            "approval": self.approval,
            "require_os_layer": self.require_os_layer,
            "limits": dict(self.limits),
        }


@dataclass(frozen=True, slots=True)
class Revocation:
    """A revoked plugin (one version or every version) or a revoked author key."""

    reason: str
    plugin_id: str | None = None
    version: str | None = None
    author_key_id: str | None = None

    def applies(self, plugin_id: str, version: str, author_key_id: str | None) -> bool:
        if self.author_key_id is not None:
            return author_key_id == self.author_key_id
        return self.plugin_id == plugin_id and self.version in (None, version)


@dataclass(frozen=True, slots=True)
class ReviewedList:
    """A verified reviewed list."""

    sequence: int
    issued: str
    plugins: tuple[ReviewedPlugin, ...]
    revocations: tuple[Revocation, ...]
    digest: str
    signed_by: str

    def entry(self, plugin_id: str, version: str) -> ReviewedPlugin | None:
        return next(
            (item for item in self.plugins if item.id == plugin_id and item.version == version),
            None,
        )

    def revocation(
        self, plugin_id: str, version: str, author_key_id: str | None
    ) -> Revocation | None:
        return next(
            (item for item in self.revocations if item.applies(plugin_id, version, author_key_id)),
            None,
        )


_LIMIT_KEYS: Final = frozenset(
    {"proposals_per_run", "proposals_per_day", "batch_seconds", "memory_mb"}
)


def parse_reviewed_list(
    data: bytes, signature_data: bytes, keys: Mapping[str, bytes]
) -> ReviewedList:
    """A reviewed list, verified against the pinned reviewer ``keys``; refuses anything else."""

    if len(data) > MAX_LIST_BYTES:
        raise PluginTrustError("The reviewed list is larger than 1 MB.")
    signature = parse_signature(signature_data)
    public_key = keys.get(signature.key_id)
    if public_key is None:
        raise PluginTrustError("The reviewed list is not signed by a pinned reviewer key.")
    if not verify_signature(public_key, signature.signature, data):
        raise PluginTrustError("The reviewed list's signature does not match.")
    try:
        document = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PluginTrustError("The reviewed list is unreadable.") from exc
    if not isinstance(document, dict) or set(document) != {
        "schema",
        "sequence",
        "issued",
        "plugins",
        "revoked",
    }:
        raise PluginTrustError("The reviewed list is not one this version reads.")
    if document["schema"] != REVIEWED_LIST_SCHEMA:
        raise PluginTrustError("The reviewed list is not one this version reads.")
    sequence = document["sequence"]
    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1:
        raise PluginTrustError("The reviewed list has no sequence number.")
    issued = document["issued"]
    if not isinstance(issued, str) or re.fullmatch(r"\d{4}-\d{2}-\d{2}", issued) is None:
        raise PluginTrustError("The reviewed list has no issue date.")
    plugins = document["plugins"]
    revoked = document["revoked"]
    if not isinstance(plugins, list) or not isinstance(revoked, list) or len(plugins) > 5000:
        raise PluginTrustError("The reviewed list is not one this version reads.")
    entries = tuple(_reviewed_plugin(item) for item in plugins)
    seen = {(item.id, item.version) for item in entries}
    if len(seen) != len(entries):
        raise PluginTrustError("The reviewed list names a plugin version twice.")
    return ReviewedList(
        sequence=sequence,
        issued=issued,
        plugins=entries,
        revocations=tuple(_revocation(item) for item in revoked),
        digest=hashlib.sha256(data).hexdigest(),
        signed_by=signature.key_id,
    )


def _reviewed_plugin(document: object) -> ReviewedPlugin:
    allowed = {
        "id",
        "version",
        "package_sha256",
        "component_sha256",
        "author_key_id",
        "author_public_key",
        "permissions",
        "approval",
        "require_os_layer",
        "limits",
    }
    if not isinstance(document, dict) or not set(document) <= allowed:
        raise PluginTrustError("A reviewed list entry is unreadable.")
    plugin_id = document.get("id")
    version = document.get("version")
    if not valid_plugin_id(plugin_id) or not isinstance(version, str):
        raise PluginTrustError("A reviewed list entry is unreadable.")
    try:
        version_key(version)
        permissions = permissions_from_document(document.get("permissions"))
    except PluginManifestError as exc:
        raise PluginTrustError("A reviewed list entry is unreadable.") from exc
    for name in ("package_sha256", "component_sha256"):
        value = document.get(name)
        if not isinstance(value, str) or _HEX64.fullmatch(value) is None:
            raise PluginTrustError("A reviewed list entry is unreadable.")
    author = _base64(document.get("author_public_key"), "An author key", 32)
    author_id = document.get("author_key_id")
    if author_id != key_id(author):
        raise PluginTrustError("A reviewed list entry's author key id does not match its key.")
    approval = document.get("approval", "one_at_a_time")
    if approval not in ("one_at_a_time", "also_in_bulk"):
        raise PluginTrustError("A reviewed list entry is unreadable.")
    require_os_layer = document.get("require_os_layer", False)
    limits = document.get("limits", {})
    if not isinstance(require_os_layer, bool) or not isinstance(limits, dict):
        raise PluginTrustError("A reviewed list entry is unreadable.")
    if not set(limits) <= _LIMIT_KEYS or any(
        isinstance(value, bool) or not isinstance(value, int) or value < 1
        for value in limits.values()
    ):
        raise PluginTrustError("A reviewed list entry's limits are unreadable.")
    return ReviewedPlugin(
        id=str(plugin_id),
        version=version,
        package_sha256=str(document["package_sha256"]),
        component_sha256=str(document["component_sha256"]),
        author_key_id=str(author_id),
        author_public_key=author,
        permissions=permissions,
        approval=approval,
        require_os_layer=require_os_layer,
        limits={str(key): int(value) for key, value in limits.items()},
    )


def _revocation(document: object) -> Revocation:
    if not isinstance(document, dict) or not set(document) <= {
        "id",
        "version",
        "author_key_id",
        "reason",
    }:
        raise PluginTrustError("A revocation on the reviewed list is unreadable.")
    try:
        reason = shown_text(document.get("reason"), "A revocation's reason", 300)
    except PluginManifestError as exc:
        raise PluginTrustError("A revocation on the reviewed list is unreadable.") from exc
    author = document.get("author_key_id")
    plugin_id = document.get("id")
    version = document.get("version")
    if author is not None:
        if not isinstance(author, str) or _HEX32.fullmatch(author) is None or plugin_id:
            raise PluginTrustError("A revocation on the reviewed list is unreadable.")
        return Revocation(reason, author_key_id=author)
    if not valid_plugin_id(plugin_id) or (version is not None and not isinstance(version, str)):
        raise PluginTrustError("A revocation on the reviewed list is unreadable.")
    return Revocation(reason, plugin_id=str(plugin_id), version=version)


ListSource = Callable[[], tuple[bytes, bytes] | None]


def shipped_list() -> tuple[bytes, bytes] | None:
    """The reviewed list and its signature this release ships, or ``None`` (none yet)."""

    if not SHIPPED_LIST.is_file() or not SHIPPED_SIGNATURE.is_file():
        return None
    return (
        SHIPPED_LIST.read_bytes()[: MAX_LIST_BYTES + 1],
        SHIPPED_SIGNATURE.read_bytes()[: MAX_SIGNATURE_BYTES + 1],
    )


@dataclass(frozen=True, slots=True)
class TrustAuthority:
    """Where the reviewed list comes from and which reviewer keys sign it."""

    keys: Mapping[str, bytes] = field(default_factory=lambda: dict(REVIEWER_KEYS))
    source: ListSource = shipped_list

    def reviewed_list(self) -> ReviewedList:
        """The verified reviewed list, or :class:`PluginTrustError` when none can be trusted."""

        if not self.keys:
            raise PluginTrustError(
                "This build has no reviewed list yet, so only plugins in development can be "
                "installed (with developer mode on)."
            )
        loaded = self.source()
        if loaded is None:
            raise PluginTrustError("This build has no reviewed list yet.")
        data, signature = loaded
        return parse_reviewed_list(data, signature, self.keys)


@dataclass(frozen=True, slots=True)
class TrustVerdict:
    """Why a package may be installed: its reviewed list entry and the list that holds it."""

    entry: ReviewedPlugin
    reviewed_list: ReviewedList


def evaluate_package(
    *,
    plugin_id: str,
    version: str,
    package_sha256: str,
    component_sha256: str,
    files_bytes: bytes,
    signature: DetachedSignature,
    requested: PluginPermissions,
    reviewed: ReviewedList,
) -> TrustVerdict:
    """Check a signed package against the reviewed list; refuses in plain words.

    The package must be the reviewed version byte for byte (its SHA-256 and its component's),
    signed by the author key the list names, not revoked, and request no permission the
    review did not cover."""

    entry = reviewed.entry(plugin_id, version)
    if entry is None:
        raise PluginTrustError("This plugin version is not on the reviewed list.")
    revocation = reviewed.revocation(plugin_id, version, entry.author_key_id)
    if revocation is not None:
        raise PluginTrustError(f"The reviewed list revoked this plugin: {revocation.reason}")
    if package_sha256 != entry.package_sha256:
        raise PluginTrustError("This package is not the reviewed package (its SHA-256 differs).")
    if component_sha256 != entry.component_sha256:
        raise PluginTrustError("This package's component is not the reviewed component.")
    if signature.key_id != entry.author_key_id:
        raise PluginTrustError("This package is not signed by the author key that was reviewed.")
    if not verify_signature(entry.author_public_key, signature.signature, files_bytes):
        raise PluginTrustError("The author's signature over the package's files does not match.")
    if not requested.within(entry.permissions):
        raise PluginTrustError("This package requests permissions the review did not cover.")
    return TrustVerdict(entry, reviewed)


__all__ = [
    "ALGORITHM",
    "REVIEWER_KEYS",
    "TRUST_LEVELS",
    "DetachedSignature",
    "PluginTrustError",
    "ReviewedList",
    "ReviewedPlugin",
    "Revocation",
    "TrustAuthority",
    "TrustVerdict",
    "evaluate_package",
    "key_id",
    "parse_reviewed_list",
    "parse_signature",
    "shipped_list",
    "verify_signature",
]
