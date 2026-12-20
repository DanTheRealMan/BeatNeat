"""Identity of a bounded audio read kept with a measurement result.

A measurement revision proves which source supplied the decoded windows. A tag-write preview
still has to capture a whole-file digest and compare its source revision with this evidence.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, cast

from beatneat.application.source_revision import Revision

_FIELDS: Final = ("size_bytes", "modified_time_ns", "volume_id", "file_id", "change_time")
_SHA256: Final = re.compile(r"[0-9a-f]{64}")
_INVALID: Final = "The measurement evidence is invalid. Measure the track again."


@dataclass(frozen=True, slots=True)
class MeasurementRevision:
    """File revision and digests of the PCM windows actually decoded for a measurement."""

    revision: Revision
    pcm_sha256: tuple[str, ...]

    def __post_init__(self) -> None:
        size, _, _, file_id, change_time = self.revision
        if size < 0 or file_id <= 0 or change_time == 0:
            raise ValueError(_INVALID)
        if not 1 <= len(self.pcm_sha256) <= 3 or not all(
            _SHA256.fullmatch(digest) for digest in self.pcm_sha256
        ):
            raise ValueError(_INVALID)

    def document(self) -> dict[str, object]:
        result: dict[str, object] = dict(zip(_FIELDS, self.revision, strict=True))
        result["pcm_sha256"] = list(self.pcm_sha256)
        return result

    @classmethod
    def from_document(cls, value: object) -> MeasurementRevision:
        """Read stored evidence. A malformed or incomplete proof is refused."""

        if not isinstance(value, Mapping) or value.keys() != {*_FIELDS, "pcm_sha256"}:
            raise ValueError(_INVALID)
        revision = tuple(value[key] for key in _FIELDS)
        if any(type(part) is not int for part in revision):
            raise ValueError(_INVALID)
        pcm = value["pcm_sha256"]
        if not isinstance(pcm, list) or not all(isinstance(digest, str) for digest in pcm):
            raise ValueError(_INVALID)
        return cls(cast(Revision, revision), tuple(pcm))
