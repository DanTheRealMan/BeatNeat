"""Replayable output, bound to the size and digest of its preview."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from hashlib import sha256


@dataclass(frozen=True, slots=True)
class StreamedPayload:
    chunks: Callable[[], Iterable[bytes]]
    identity: tuple[int, str]

    @classmethod
    def prepare(cls, chunks: Callable[[], Iterable[bytes]]) -> "StreamedPayload":
        size = 0
        digest = sha256()
        for chunk in chunks():
            size += len(chunk)
            digest.update(chunk)
        return cls(chunks, (size, digest.hexdigest()))


def payload_identity(data: bytes | StreamedPayload) -> tuple[int, str]:
    if isinstance(data, StreamedPayload):
        return data.identity
    return len(data), sha256(data).hexdigest()
