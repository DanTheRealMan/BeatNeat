"""One planned cut at the start and end of a song (0.9.1).

The finder makes a :class:`TrimRequest`, the trim tool checks and performs it. Positions are
samples per channel in the audio as a gapless decoder plays it: what ``audio/decoded_audio``
returns, after an MP3's encoder delay and padding are left out.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any, Final, Literal, get_args

type TrimReason = Literal["silence", "previous_song", "next_song"]
TRIM_REASONS: Final[frozenset[str]] = frozenset(get_args(TrimReason.__value__))


@dataclass(frozen=True, slots=True)
class TrimRequest:
    path: str
    size_bytes: int  # the file the plan was made for
    modified_time_ns: int
    sample_rate: int
    total_samples: int  # decoded length, per channel, after the encoder delay/padding
    keep_from: int  # first sample kept (0: nothing cut at the start)
    keep_to: int  # one past the last sample kept (total_samples: nothing at the end)
    start_reason: TrimReason | None
    end_reason: TrimReason | None

    def __post_init__(self) -> None:
        if not isinstance(self.path, str) or not self.path.strip() or "\0" in self.path:
            raise ValueError("A trim needs the path of one file.")
        for name in (
            "size_bytes",
            "modified_time_ns",
            "sample_rate",
            "total_samples",
            "keep_from",
            "keep_to",
        ):
            if type(getattr(self, name)) is not int:
                raise ValueError(f"A trim's {name} is a whole number.")
        if self.size_bytes <= 0 or self.sample_rate <= 0 or self.total_samples <= 0:
            raise ValueError("A trim needs the file's size, sample rate and length.")
        if not 0 <= self.keep_from < self.keep_to <= self.total_samples:
            raise ValueError("A trim keeps at least one sample inside the file's length.")
        for label, reason, cut in (
            ("start", self.start_reason, self.keep_from > 0),
            ("end", self.end_reason, self.keep_to < self.total_samples),
        ):
            if reason is not None and reason not in TRIM_REASONS:
                raise ValueError(f"A trim's {label} reason is one of {sorted(TRIM_REASONS)}.")
            if cut != (reason is not None):
                raise ValueError(
                    f"A trim names a reason for the {label} exactly when something is cut there."
                )

    @property
    def cuts_start(self) -> bool:
        return self.keep_from > 0

    @property
    def cuts_end(self) -> bool:
        return self.keep_to < self.total_samples

    @property
    def kept_samples(self) -> int:
        return self.keep_to - self.keep_from

    def document(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_document(cls, document: object) -> TrimRequest:
        """Read one request of an operation; missing, unknown or wrong fields are refused."""

        if not isinstance(document, Mapping):
            raise ValueError("Each trim request is an object with a path and the samples to keep.")
        values = dict(document)
        known = cls.__dataclass_fields__.keys()
        if unknown := sorted(str(key) for key in values.keys() - known):
            raise ValueError(f"Unknown trim request fields: {', '.join(unknown)}.")
        optional = {"start_reason", "end_reason"}
        if missing := sorted(known - values.keys() - optional):
            raise ValueError(f"A trim request needs: {', '.join(missing)}.")
        return cls(**{**dict.fromkeys(optional), **values, "path": str(values["path"])})


__all__ = ["TRIM_REASONS", "TrimReason", "TrimRequest"]
