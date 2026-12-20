"""The reviewed-cover store: reviewed cover bytes kept by SHA-256 (0.7.69, roadmap 5c).

A reviewer pins a cover by its URL and the SHA-256 of the bytes they viewed. In a measured library
about one in twenty reviewed covers failed at the write: a Cover Art Archive rendition that no
longer answered, a CDN that served other bytes at the same address on cached and fresh downloads,
and album changes were deferred and finished by hand. The store keeps the bytes the tool fetched and
accepted for a pin when a choice is first previewed and checked (Full Auto's preview, an
``artwork.embed`` preview, a write), so a later fetch failure or byte variant can use exactly the
bytes that were accepted.

Layout, inside the application data folder (``reviewed-covers``)::

    objects/<sha256[:2]>/<sha256>     the image bytes, named by their own SHA-256
    index-v1.json                     {"schema_version": 1, "entries": {sha: facts},
                                       "pins": {reviewed sha256: stored sha256}}

Every read checks the bytes against their name and validates them as an image again (format
signature, complete decode, the decoded-size limits), so a damaged or replaced object is never
returned. Writes are atomic (a temporary file, then a replace). The store is bounded: past
``max_bytes`` the oldest objects are removed first. Nothing here writes media.

0.7.96 part C: an entry may keep its picture's fingerprint (``fingerprint``,
with the object's size and modification time it was taken from, ``fingerprint_of``), so a
reviewer decision's cover reference is read from the index without decoding the image again; a
replaced or changed object is read, checked and fingerprinted again. The parsed index is kept in
memory by the index file's size and modification time.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from beatneat.providers.artwork import ArtworkImageBytes, validate_artwork_bytes
from beatneat.providers.http import ProviderResponseError
from beatneat.providers.reviewer_artwork import ReviewerArtworkError, ReviewerImageChoice

REVIEWED_COVER_STORE_DIRECTORY = "reviewed-covers"
_INDEX_NAME = "index-v1.json"
# 0.8.65 verification: the index's writers take this file's lock, across processes too (the
# desktop and the automation server share the store beside the database).
_LOCK_NAME = "index-v1.lock"
_LOCK_SECONDS = 10.0
_SHA256 = re.compile(r"[0-9a-f]{64}")
_DEFAULT_MAX_BYTES = 2 * 1024**3
_MAX_OBJECT_BYTES = 25_000_000
_MAX_ENTRIES = 50_000
_CONTENT_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
# 0.7.96 part C: the parsed index by store root, with the index file's
# (size, modification time) it was parsed from. Readers share it and never change it; a writer
# changes a copy and replaces it after saving.
_INDEX_CACHE: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}
_INDEX_CACHE_LOCK = threading.Lock()
_INDEX_CACHE_ROOTS = 8

Fingerprinter = Callable[[bytes], Mapping[str, Any] | None]


@dataclass(frozen=True, slots=True)
class StoredCover:
    """One stored cover: its own SHA-256, how it was accepted, and its validated bytes."""

    sha256: str
    image: ArtworkImageBytes
    provider_key: str | None
    source_url: str | None
    stored_at: str
    # How the stored bytes answered the pin they were stored for: "exact" (the pin is their
    # SHA-256) or the pixel-equivalence check that accepted them.
    match: str

    def document(self) -> dict[str, Any]:
        return {
            "sha256": self.sha256,
            "provider_key": self.provider_key,
            "source_url": self.source_url,
            "stored_at": self.stored_at,
            "match": self.match,
            "content_type": self.image.content_type,
            "width": self.image.width,
            "height": self.image.height,
            "size_bytes": len(self.image.data),
        }


@dataclass(frozen=True, slots=True)
class StoredFingerprint:
    """0.7.96 part C: the fingerprint document kept for a pin's bytes."""

    sha256: str
    document: Mapping[str, Any]
    exact: bool
    # "index": read from the index without a decode; "decoded": the object was read, checked
    # and fingerprinted (the first time, or because it changed).
    source: str


def _lock_first_byte(handle: Any) -> None:
    if sys.platform == "win32":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_first_byte(handle: Any) -> None:
    with suppress(OSError):
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


class ReviewedCoverStore:
    """A bounded, content-addressed store of reviewed cover bytes (thread-safe)."""

    def __init__(
        self,
        root: Path,
        *,
        max_bytes: int = _DEFAULT_MAX_BYTES,
        fingerprinter: Fingerprinter | None = None,
    ) -> None:
        if not 1 <= max_bytes <= 64 * 1024**3:
            raise ValueError("The reviewed-cover store limit must be between 1 byte and 64 GB.")
        self._root = root
        self._max_bytes = max_bytes
        self._fingerprinter = fingerprinter
        self._lock = threading.Lock()

    @property
    def root(self) -> Path:
        return self._root

    def put(
        self,
        image: ArtworkImageBytes,
        *,
        pins: Iterable[str] = (),
        provider_key: str | None = None,
        source_url: str | None = None,
        match: str = "exact",
    ) -> StoredCover:
        """Keep ``image``'s bytes and answer each reviewed SHA-256 in ``pins`` with them.

        The bytes are validated as an image first. A pin is never re-pointed to other bytes: the
        first bytes accepted for a pin stay its answer (an exact copy of the pin always wins).
        """

        data = bytes(image.data)
        if not 1 <= len(data) <= _MAX_OBJECT_BYTES:
            raise ValueError("A reviewed cover is empty or larger than 25 MB.")
        if image.content_type not in _CONTENT_TYPES:
            raise ValueError("A reviewed cover must be a JPEG, PNG or WebP image.")
        validated = validate_artwork_bytes(
            url=image.url,
            content_type=image.content_type,
            data=data,
            final_url=image.final_url or image.url,
        )
        digest = hashlib.sha256(data).hexdigest()
        clean_pins = [
            pin.lower() for pin in pins if isinstance(pin, str) and _SHA256.fullmatch(pin.lower())
        ]
        stored_at = datetime.now(UTC).isoformat()
        with self._writing():
            index = self._writable_index()
            entries: dict[str, Any] = index["entries"]
            pin_map: dict[str, str] = index["pins"]
            if digest not in entries or not self._object_path(digest).is_file():
                self._write_object(digest, data)
                entries[digest] = {
                    "content_type": validated.content_type,
                    "width": validated.width,
                    "height": validated.height,
                    "size_bytes": len(data),
                    "provider_key": provider_key,
                    "source_url": source_url,
                    "final_url": validated.final_url,
                    "stored_at": stored_at,
                    "match": match,
                    **self._fingerprint_fields(digest, data),
                }
            for pin in clean_pins:
                current = pin_map.get(pin)
                if current is None or (current != pin and pin == digest):
                    pin_map[pin] = digest
            self._evict(index, keep=digest)
            self._save_index(index)
            entry = entries[digest]
        return StoredCover(
            sha256=digest,
            image=validated,
            provider_key=entry.get("provider_key"),
            source_url=entry.get("source_url"),
            stored_at=str(entry.get("stored_at")),
            match=str(entry.get("match") or match),
        )

    def for_pin(self, pin: str) -> StoredCover | None:
        """The bytes stored for a reviewed SHA-256: its exact copy, else the accepted bytes."""

        key = pin.lower() if isinstance(pin, str) else ""
        if not _SHA256.fullmatch(key):
            return None
        with self._lock:
            index = self._load_index()
            target = key if key in index["entries"] else index["pins"].get(key)
            if not isinstance(target, str):
                return None
            entry = index["entries"].get(target)
        if not isinstance(entry, dict):
            return None
        return self._read(target, entry, exact=target == key)

    def contains(self, pin: str) -> bool:
        return self.for_pin(pin) is not None

    def recent(self, *, limit: int = 24) -> tuple[StoredCover, ...]:
        """Read a bounded page of covers eligible to be used by their saved pin."""

        if not 1 <= limit <= 48:
            raise ValueError("Choose between 1 and 48 saved covers.")
        with self._lock:
            entries = self._load_index()["entries"]
            newest = sorted(
                (
                    (key, entry)
                    for key, entry in entries.items()
                    if _SHA256.fullmatch(key) and isinstance(entry, dict) and _usable_pin(entry)
                ),
                key=lambda item: (str(item[1].get("stored_at") or ""), item[0]),
                reverse=True,
            )[:limit]
        return tuple(
            stored
            for key, entry in newest
            if (stored := self._read(key, entry, exact=True)) is not None
        )

    def has_pin(self, pin: str) -> bool:
        """0.7.96 part C: the index answers the pin and its object exists
        (no read, no decode: ``for_pin`` still checks the bytes when they are used)."""

        key = pin.lower() if isinstance(pin, str) else ""
        if not _SHA256.fullmatch(key):
            return False
        with self._lock:
            index = self._load_index()
            target = key if key in index["entries"] else index["pins"].get(key)
        return isinstance(target, str) and self._object_path(target).is_file()

    def fingerprint_for_pin(self, pin: str) -> StoredFingerprint | None:
        """0.7.96 part C: the fingerprint of the bytes stored for a pin.

        Read from the index without a decode while the object keeps the size and modification
        time it was fingerprinted at; otherwise (an older entry, a changed or replaced object)
        the object is read and checked as ``for_pin`` reads it, fingerprinted, and the index
        remembers it. None without a fingerprinter or when nothing valid is stored."""

        key = pin.lower() if isinstance(pin, str) else ""
        if self._fingerprinter is None or not _SHA256.fullmatch(key):
            return None
        with self._lock:
            index = self._load_index()
            target = key if key in index["entries"] else index["pins"].get(key)
            if not isinstance(target, str):
                return None
            entry = index["entries"].get(target)
        if not isinstance(entry, dict):
            return None
        document = entry.get("fingerprint")
        if isinstance(document, dict) and entry.get("fingerprint_of") == self._object_stamp(target):
            return StoredFingerprint(target, document, target == key, "index")
        stored = self._read(target, entry, exact=target == key)
        if stored is None:
            return None
        fields = self._fingerprint_fields(target, stored.image.data)
        if not fields:
            return None
        with self._writing():
            index = self._writable_index()
            current = index["entries"].get(target)
            if isinstance(current, dict):
                index["entries"][target] = {**current, **fields}
                with suppress(OSError):
                    self._save_index(index)
        return StoredFingerprint(target, fields["fingerprint"], target == key, "decoded")

    def summary(self) -> dict[str, Any]:
        with self._lock:
            index = self._load_index()
        sizes = [
            int(entry.get("size_bytes") or 0)
            for entry in index["entries"].values()
            if isinstance(entry, dict)
        ]
        return {
            "root": str(self._root),
            "object_count": len(sizes),
            "pin_count": len(index["pins"]),
            "size_bytes": sum(sizes),
            "max_bytes": self._max_bytes,
        }

    # -- internals -------------------------------------------------------------------------

    @contextmanager
    def _writing(self) -> Iterator[None]:
        """0.8.65 verification: one writer of the index at a time, in this process (the thread
        lock) and across processes (an OS lock on ``index-v1.lock``'s first byte, released when
        its file closes, even after a crash). Before, two processes could each read the index,
        add their own picture and save, and the second save dropped the first one's entry.
        OSError after ``_LOCK_SECONDS`` of another process holding it."""

        with self._lock:
            self._root.mkdir(parents=True, exist_ok=True)
            with (self._root / _LOCK_NAME).open("a+b") as handle:
                end = time.monotonic() + _LOCK_SECONDS
                while True:
                    try:
                        _lock_first_byte(handle)
                        break
                    except OSError as exc:
                        if time.monotonic() >= end:
                            raise OSError(
                                "Another BeatNeat process is saving a reviewed cover; try again."
                            ) from exc
                        time.sleep(0.05)
                try:
                    # The parsed index is kept by the file's size and modification time, so
                    # what another process saved is read again here.
                    yield
                finally:
                    _unlock_first_byte(handle)

    def _read(self, digest: str, entry: dict[str, Any], *, exact: bool) -> StoredCover | None:
        path = self._object_path(digest)
        try:
            data = path.read_bytes()
        except OSError:
            return None
        if hashlib.sha256(data).hexdigest() != digest:
            return None
        content_type = entry.get("content_type")
        final_url = entry.get("final_url") or entry.get("source_url") or path.as_uri()
        if not isinstance(content_type, str) or content_type not in _CONTENT_TYPES:
            return None
        try:
            image = validate_artwork_bytes(
                url=str(entry.get("source_url") or final_url),
                content_type=content_type,
                data=data,
                final_url=str(final_url),
            )
        except (ProviderResponseError, ValueError):
            return None
        return StoredCover(
            sha256=digest,
            image=image,
            provider_key=entry.get("provider_key"),
            source_url=entry.get("source_url"),
            stored_at=str(entry.get("stored_at")),
            match="exact" if exact else str(entry.get("match") or "accepted"),
        )

    def _object_path(self, digest: str) -> Path:
        return self._root / "objects" / digest[:2] / digest

    def _object_stamp(self, digest: str) -> list[int] | None:
        try:
            status = self._object_path(digest).stat()
        except OSError:
            return None
        return [int(status.st_size), int(status.st_mtime_ns)]

    def _fingerprint_fields(self, digest: str, data: bytes) -> dict[str, Any]:
        """``fingerprint`` and ``fingerprint_of`` for an object just written or read."""

        if self._fingerprinter is None:
            return {}
        try:
            document = self._fingerprinter(data)
        except (OSError, ValueError):
            return {}
        stamp = self._object_stamp(digest)
        if not isinstance(document, Mapping) or stamp is None:
            return {}
        return {"fingerprint": dict(document), "fingerprint_of": stamp}

    def _write_object(self, digest: str, data: bytes) -> None:
        path = self._object_path(digest)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
        try:
            temporary.write_bytes(data)
            os.replace(temporary, path)
        except OSError:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
            raise

    def _index_stamp(self) -> tuple[int, int] | None:
        try:
            status = (self._root / _INDEX_NAME).stat()
        except OSError:
            return None
        return int(status.st_size), int(status.st_mtime_ns)

    def _load_index(self) -> dict[str, Any]:
        """The parsed index, shared with other readers: never changed in place."""

        key = str(self._root)
        stamp = self._index_stamp()
        if stamp is not None:
            with _INDEX_CACHE_LOCK:
                cached = _INDEX_CACHE.get(key)
            if cached is not None and cached[0] == stamp:
                return cached[1]
        index = self._parse_index()
        if stamp is not None and stamp == self._index_stamp():
            _remember_index(key, stamp, index)
        return index

    def _writable_index(self) -> dict[str, Any]:
        """A copy of the index a writer may change (its entries are replaced, not edited)."""

        index = self._load_index()
        return {
            "schema_version": 1,
            "entries": dict(index["entries"]),
            "pins": dict(index["pins"]),
        }

    def _parse_index(self) -> dict[str, Any]:
        path = self._root / _INDEX_NAME
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            return {"schema_version": 1, "entries": {}, "pins": {}}
        if not isinstance(raw, dict) or raw.get("schema_version") != 1:
            return {"schema_version": 1, "entries": {}, "pins": {}}
        entries = raw.get("entries")
        pins = raw.get("pins")
        return {
            "schema_version": 1,
            "entries": {
                key: value
                for key, value in (entries if isinstance(entries, dict) else {}).items()
                if isinstance(key, str) and _SHA256.fullmatch(key) and isinstance(value, dict)
            },
            "pins": {
                key: value
                for key, value in (pins if isinstance(pins, dict) else {}).items()
                if isinstance(key, str)
                and isinstance(value, str)
                and _SHA256.fullmatch(key)
                and _SHA256.fullmatch(value)
            },
        }

    def _save_index(self, index: dict[str, Any]) -> None:
        self._root.mkdir(parents=True, exist_ok=True)
        path = self._root / _INDEX_NAME
        temporary = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
        try:
            temporary.write_text(
                json.dumps(index, sort_keys=True, separators=(",", ":")), encoding="utf-8"
            )
            os.replace(temporary, path)
        except OSError:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
            with _INDEX_CACHE_LOCK:
                _INDEX_CACHE.pop(str(self._root), None)
            raise
        stamp = self._index_stamp()
        if stamp is None:
            with _INDEX_CACHE_LOCK:
                _INDEX_CACHE.pop(str(self._root), None)
        else:
            _remember_index(str(self._root), stamp, index)

    def _evict(self, index: dict[str, Any], *, keep: str) -> None:
        """Remove the oldest objects while the store is over its limits (never ``keep``)."""

        entries: dict[str, Any] = index["entries"]
        total = sum(int(entry.get("size_bytes") or 0) for entry in entries.values())
        if total <= self._max_bytes and len(entries) <= _MAX_ENTRIES:
            return
        for digest in sorted(entries, key=lambda key: str(entries[key].get("stored_at") or "")):
            if total <= self._max_bytes and len(entries) <= _MAX_ENTRIES:
                break
            if digest == keep:
                continue
            total -= int(entries[digest].get("size_bytes") or 0)
            del entries[digest]
            with suppress(OSError):
                self._object_path(digest).unlink(missing_ok=True)
        live = set(entries)
        index["pins"] = {pin: target for pin, target in index["pins"].items() if target in live}


def _remember_index(key: str, stamp: tuple[int, int], index: dict[str, Any]) -> None:
    """Keep a parsed index (the most recent ``_INDEX_CACHE_ROOTS`` stores)."""

    with _INDEX_CACHE_LOCK:
        _INDEX_CACHE.pop(key, None)
        _INDEX_CACHE[key] = (stamp, index)
        while len(_INDEX_CACHE) > _INDEX_CACHE_ROOTS:
            _INDEX_CACHE.pop(next(iter(_INDEX_CACHE)))


def larger_rendition_pin(pin: str) -> str:
    """0.7.96 part C: the store key of a reviewed pin's larger rendition.

    The plan stores the largest rendition of a pinned picture the provider serves (0.7.86's
    resolution rule) next to the pinned bytes, answering this derived key (a SHA-256 no image's
    bytes have), so a write from the store embeds it without a provider request and the index
    format stays as it was."""

    return hashlib.sha256(f"mp3-cleaner-larger-rendition:{pin.lower()}".encode()).hexdigest()


def _usable_pin(entry: Mapping[str, Any]) -> bool:
    url = entry.get("source_url")
    if not isinstance(url, str):
        return False
    provider = entry.get("provider_key")
    try:
        ReviewerImageChoice.for_url(
            url, provider_key=provider if isinstance(provider, str) else None
        )
    except ReviewerArtworkError:
        return False
    return True


def reviewed_cover_store_for(
    data_dir: Path, *, fingerprinter: Fingerprinter | None = None
) -> ReviewedCoverStore:
    """The application's store, inside its data folder."""

    return ReviewedCoverStore(
        data_dir / REVIEWED_COVER_STORE_DIRECTORY, fingerprinter=fingerprinter
    )


__all__ = [
    "REVIEWED_COVER_STORE_DIRECTORY",
    "ReviewedCoverStore",
    "StoredCover",
    "StoredFingerprint",
    "reviewed_cover_store_for",
]
