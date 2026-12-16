"""The Google-grounded result that belongs to one open Review selection."""

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class GroundedResult:
    answer: str = field(repr=False)
    sources: tuple[tuple[str, str], ...] = field(repr=False)
    suggestions_html: str = field(repr=False)
