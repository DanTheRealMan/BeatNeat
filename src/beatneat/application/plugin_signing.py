"""The reviewer's signing step: the reviewer key in the keyring, and the reviewed list.

Only the designated reviewer signs the list that lets a plugin version install. The key
never leaves the reviewer's computer and no program here ever shows it:

* :meth:`SigningKeys.create` makes an Ed25519 key for a role (``reviewer``, or ``author`` for the
  project's own example plugins) and keeps it in the keyring (Windows: the Credential Manager)
  under :data:`KEYRING_SERVICE`; it refuses to replace a key that exists, and creations are
  serialized across processes by a lock file, so two at once never both write a key.
* The keyring's own error texts never reach the terminal or the window: a failure is one of the
  app's fixed messages (:data:`KEYRING_UNREADABLE`, :data:`KEYRING_REFUSED`).
* :meth:`SigningKeys.export` gives the **public** key only (its id and the line to pin it in
  ``application/plugin_trust.REVIEWER_KEYS``). Nothing here returns or prints a private key.
* :func:`preview_list` reads the reviewed packages and shows exactly what a signature would
  cover: each plugin's id, version, package SHA-256, component SHA-256, the SHA-256 of its signed
  file list, its author key and the permissions reviewed, the list's sequence and date, and the
  SHA-256 of the list's exact bytes (its ``confirmation_id``). Each package's author signature
  is checked against the author keys given.
* :meth:`SigningKeys.sign_list` builds the same list again and signs it only when its digest is
  the preview's. It writes ``reviewed.json`` and ``reviewed.json.sig`` into a private staging
  folder beside the destination, checks the pair as written, and only then publishes the pair
  as the destination folder, which must be new (or empty): a pair is never half written.

Tests give :class:`SigningKeys` a fake keyring backend and a key made inside the test; nothing
here reads or writes the real keyring unless the reviewer runs it.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal, Protocol

from beatneat.application.plugin_packages import PluginPackage, read_package
from beatneat.application.plugin_trust import (
    ALGORITHM,
    REVIEWED_LIST_SCHEMA,
    SIGNATURE_SCHEMA,
    key_id,
    parse_reviewed_list,
    verify_signature,
)
from beatneat.domain.plugin_package import PluginPackageError

KEYRING_SERVICE: Final = "MP3 Cleaner plugin signing"
Role = Literal["reviewer", "author"]
ROLES: Final[tuple[Role, ...]] = ("reviewer", "author")
LIST_NAME: Final = "reviewed.json"
SIGNATURE_NAME: Final = "reviewed.json.sig"
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
KEYRING_UNREADABLE: Final = "This computer's keyring could not be read."
KEYRING_REFUSED: Final = "This computer's keyring did not keep the key; nothing was created."
LOCK_NAME: Final = "plugin-signing.lock"
LOCK_SECONDS: Final = 15.0


class SigningError(ValueError):
    """A signing step this host refuses, in plain words."""


class KeyringBackend(Protocol):
    """The part of the ``keyring`` module this uses (tests give a fake)."""

    def get_password(self, service_name: str, username: str) -> str | None: ...

    def set_password(self, service_name: str, username: str, password: str) -> None: ...


def default_backend() -> KeyringBackend:
    """The operating system's keyring (the ``keyring`` package)."""

    import keyring

    backend: KeyringBackend = keyring
    return backend


def _username(role: Role) -> str:
    if role not in ROLES:
        raise SigningError("A signing key is the reviewer's or the author's.")
    return f"{role}-ed25519"


def _ed25519() -> Any:
    try:
        from cryptography.hazmat.primitives.asymmetric import ed25519
    except ImportError as exc:  # fail closed without the library
        raise SigningError("Signing needs the cryptography package.") from exc
    return ed25519


def _public_bytes(private: Any) -> bytes:
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    return bytes(private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))


@dataclass(frozen=True, slots=True)
class PublicKey:
    """A signing key's public half: all that ever leaves the keyring."""

    role: Role
    key_id: str
    public_key: bytes

    def document(self) -> dict[str, Any]:
        encoded = base64.b64encode(self.public_key).decode("ascii")
        return {
            "role": self.role,
            "key_id": self.key_id,
            "public_key": encoded,
            "pin": f'"{self.key_id}": base64.b64decode("{encoded}"),',
        }


def read_public_key(path: Path) -> tuple[str, bytes]:
    """An exported public key file: (its key id, the key), checked."""

    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        public = base64.b64decode(str(document["public_key"]), validate=True)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SigningError(f"{path.name} is not an exported public key.") from exc
    if len(public) != 32 or document.get("key_id") != key_id(public):
        raise SigningError(f"{path.name} is not an exported public key.")
    return key_id(public), public


def _lock_file(handle: Any) -> None:
    if sys.platform == "win32":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_file(handle: Any) -> None:
    with contextlib.suppress(OSError):
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def exclusive(path: Path, seconds: float = LOCK_SECONDS) -> Iterator[None]:
    """One holder at a time across processes (a lock on ``path``'s first byte), or
    :class:`SigningError` after ``seconds``. Closing the file releases it, even after a crash."""

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        end = time.monotonic() + seconds
        while True:
            try:
                _lock_file(handle)
                break
            except OSError as exc:
                if time.monotonic() >= end:
                    raise SigningError(
                        "Another program is creating a signing key now; try again."
                    ) from exc
                time.sleep(0.05)
        try:
            yield
        finally:
            _unlock_file(handle)


def default_lock_path() -> Path:
    """The lock file that serializes key creation for this user (in the app's data folder)."""

    from beatneat.config import AppPaths

    return AppPaths.from_platform().data_dir / LOCK_NAME


class SigningKeys:
    """The signing keys kept in the keyring."""

    def __init__(
        self, backend: KeyringBackend | None = None, *, lock_path: Path | None = None
    ) -> None:
        self._backend = backend
        self._lock_path = lock_path

    @property
    def backend(self) -> KeyringBackend:
        if self._backend is None:
            self._backend = default_backend()
        return self._backend

    def _stored(self, role: Role) -> str | None:
        try:
            return self.backend.get_password(KEYRING_SERVICE, _username(role))
        except SigningError:
            raise
        except Exception as exc:  # the keyring's own errors (locked, no backend, refused)
            # Its text stays out of the app's words: it may say anything about the key.
            raise SigningError(KEYRING_UNREADABLE) from exc

    def _private(self, role: Role) -> Any:
        stored = self._stored(role)
        if not stored:
            raise SigningError(
                f"There is no {role} key in this computer's keyring; create it first."
            )
        try:
            raw = base64.b64decode(stored, validate=True)
            return _ed25519().Ed25519PrivateKey.from_private_bytes(raw)
        except ValueError as exc:
            raise SigningError(f"The {role} key in the keyring is unreadable.") from exc

    def exists(self, role: Role) -> bool:
        return bool(self._stored(role))

    def create(self, role: Role) -> PublicKey:
        """A new key for ``role`` in the keyring; refuses to replace one. The check and the
        write are one step for every process of this user (:func:`exclusive`), and the key is
        read back: a key another writer stored meanwhile is never replaced or claimed."""

        _username(role)
        with exclusive(self._lock_path or default_lock_path()):
            if self.exists(role):
                raise SigningError(
                    f"A {role} key is already in this computer's keyring; it is never replaced."
                )
            from cryptography.hazmat.primitives.serialization import (
                Encoding,
                NoEncryption,
                PrivateFormat,
            )

            private = _ed25519().Ed25519PrivateKey.generate()
            raw = private.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
            encoded = base64.b64encode(raw).decode("ascii")
            try:
                self.backend.set_password(KEYRING_SERVICE, _username(role), encoded)
            except Exception as exc:  # the keyring's own errors; their text stays out
                raise SigningError(KEYRING_REFUSED) from exc
            if self._stored(role) != encoded:
                raise SigningError(
                    f"Another {role} key was stored at the same time; this one was not kept."
                )
        return self.export(role)

    def export(self, role: Role) -> PublicKey:
        """The key's public half (never the private key)."""

        public = _public_bytes(self._private(role))
        return PublicKey(role, key_id(public), public)

    def signature(self, role: Role, message: bytes) -> bytes:
        """A detached signature document over ``message`` (``signature.json`` or the list's)."""

        private = self._private(role)
        public = _public_bytes(private)
        return json.dumps(
            {
                "schema": SIGNATURE_SCHEMA,
                "algorithm": ALGORITHM,
                "key_id": key_id(public),
                "signature": base64.b64encode(private.sign(message)).decode("ascii"),
            },
            separators=(",", ":"),
        ).encode("utf-8")

    def sign_list(
        self,
        packages: Sequence[Path],
        *,
        author_keys: Mapping[str, bytes],
        sequence: int,
        issued: str,
        confirmation_id: str,
        output: Path,
        revoked: Sequence[Mapping[str, Any]] = (),
    ) -> dict[str, Any]:
        """Sign the reviewed list the preview showed, and write it and its signature."""

        preview = preview_list(
            packages, author_keys=author_keys, sequence=sequence, issued=issued, revoked=revoked
        )
        if preview["confirmation_id"] != confirmation_id:
            raise SigningError(
                "The packages, the author keys, the sequence or the date changed since the "
                "preview. Preview again."
            )
        data = list_bytes(preview["document"])
        signature = self.signature("reviewer", data)
        reviewer = self.export("reviewer")
        # What the app will read: the list must verify with the reviewer's public key.
        parse_reviewed_list(data, signature, {reviewer.key_id: reviewer.public_key})
        publish_pair(output, data, signature, {reviewer.key_id: reviewer.public_key})
        return {
            "signed": True,
            "list": str(output / LIST_NAME),
            "signature": str(output / SIGNATURE_NAME),
            "reviewer_key_id": reviewer.key_id,
            "list_sha256": hashlib.sha256(data).hexdigest(),
            "plugins": preview["plugins"],
        }


def publish_pair(output: Path, data: bytes, signature: bytes, keys: Mapping[str, bytes]) -> None:
    """Write the list and its signature into a private staging folder beside ``output``, check
    the pair as written, then publish it as ``output`` (new, or empty) in one rename."""

    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise SigningError(
            f"{output} already holds files. Sign into a new folder, so an earlier list and its "
            "signature are never mixed."
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{output.name}.signing-", dir=output.parent))
    try:
        for name, body in ((LIST_NAME, data), (SIGNATURE_NAME, signature)):
            with (staging / name).open("xb") as handle:
                handle.write(body)
                handle.flush()
                os.fsync(handle.fileno())
        written = (staging / LIST_NAME).read_bytes(), (staging / SIGNATURE_NAME).read_bytes()
        if written != (data, signature):
            raise SigningError("The signed list did not read back as written; nothing was saved.")
        parse_reviewed_list(written[0], written[1], keys)
        if output.exists():
            output.rmdir()  # empty, checked above
        os.replace(staging, output)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def list_bytes(document: Mapping[str, Any]) -> bytes:
    """The reviewed list's exact bytes (what the signature covers)."""

    return (json.dumps(dict(document), indent=1, sort_keys=True) + "\n").encode("utf-8")


def _entry(package: PluginPackage, author_keys: Mapping[str, bytes]) -> dict[str, Any]:
    signature = package.signature
    if signature is None:
        raise SigningError(f"{package.source.name} is not signed by its author.")
    public = author_keys.get(signature.key_id)
    if public is None:
        raise SigningError(
            f"{package.source.name} is signed by an author key you did not give (key "
            f"{signature.key_id})."
        )
    if not verify_signature(public, signature.signature, package.files_bytes):
        raise SigningError(f"The author's signature of {package.source.name} does not match.")
    return {
        "id": package.manifest.id,
        "version": package.manifest.version,
        "package_sha256": package.sha256,
        "component_sha256": package.component_sha256,
        "author_key_id": signature.key_id,
        "author_public_key": base64.b64encode(public).decode("ascii"),
        "permissions": package.manifest.permissions.document(),
        "approval": "one_at_a_time",
    }


def preview_list(
    packages: Sequence[Path],
    *,
    author_keys: Mapping[str, bytes],
    sequence: int,
    issued: str,
    revoked: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Exactly what signing would cover, and the ``confirmation_id`` (the list's SHA-256)."""

    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1:
        raise SigningError("The list's sequence is a whole number from 1.")
    if _DATE.fullmatch(issued) is None:
        raise SigningError("The list's date is written YYYY-MM-DD.")
    if not packages:
        raise SigningError("Name at least one reviewed package.")
    entries: list[dict[str, Any]] = []
    shown: list[dict[str, Any]] = []
    for path in packages:
        try:
            package = read_package(path)
        except PluginPackageError as exc:
            raise SigningError(f"{path.name}: {exc}") from exc
        entry = _entry(package, author_keys)
        if any(
            (item["id"], item["version"]) == (entry["id"], entry["version"]) for item in entries
        ):
            raise SigningError(f"{entry['id']} {entry['version']} is named twice.")
        entries.append(entry)
        shown.append(
            {
                "id": entry["id"],
                "version": entry["version"],
                "package": path.name,
                "package_sha256": entry["package_sha256"],
                "component_sha256": entry["component_sha256"],
                "files_sha256": hashlib.sha256(package.files_bytes).hexdigest(),
                "author_key_id": entry["author_key_id"],
                "permissions": entry["permissions"],
            }
        )
    entries.sort(key=lambda item: (item["id"], item["version"]))
    document = {
        "schema": REVIEWED_LIST_SCHEMA,
        "sequence": sequence,
        "issued": issued,
        "plugins": entries,
        "revoked": [dict(item) for item in revoked],
    }
    data = list_bytes(document)
    digest = hashlib.sha256(data).hexdigest()
    return {
        "plugins": sorted(shown, key=lambda item: (item["id"], item["version"])),
        "sequence": sequence,
        "issued": issued,
        "revoked": len(revoked),
        "list_sha256": digest,
        "confirmation_id": digest,
        "document": document,
    }


__all__ = [
    "KEYRING_REFUSED",
    "KEYRING_SERVICE",
    "KEYRING_UNREADABLE",
    "LIST_NAME",
    "LOCK_NAME",
    "ROLES",
    "SIGNATURE_NAME",
    "KeyringBackend",
    "PublicKey",
    "Role",
    "SigningError",
    "SigningKeys",
    "default_backend",
    "default_lock_path",
    "exclusive",
    "list_bytes",
    "preview_list",
    "publish_pair",
    "read_public_key",
]
