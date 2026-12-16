"""Exact work and movement values for a single recording."""

from dataclasses import dataclass

MAX_MOVEMENT_NUMBER = 65_535
MAX_CLASSICAL_TITLE_LENGTH = 300


@dataclass(frozen=True, slots=True)
class ClassicalTags:
    work: str
    movement_name: str
    movement_number: int

    def __post_init__(self) -> None:
        for title in (self.work, self.movement_name):
            if (
                not isinstance(title, str)
                or not 1 <= len(title) <= MAX_CLASSICAL_TITLE_LENGTH
                or title.strip() != title
                or not title.isprintable()
            ):
                raise ValueError("A classical title must be bounded, non-blank text.")
        if (
            type(self.movement_number) is not int
            or not 1 <= self.movement_number <= MAX_MOVEMENT_NUMBER
        ):
            raise ValueError("The movement number must be a positive bounded integer.")

    def document(self) -> dict[str, str | int]:
        return {
            "work": self.work,
            "movement_name": self.movement_name,
            "movement_number": self.movement_number,
        }

    @classmethod
    def from_document(cls, document: object) -> "ClassicalTags":
        if not isinstance(document, dict) or set(document) != {
            "work",
            "movement_name",
            "movement_number",
        }:
            raise ValueError("The classical tag document has an unexpected shape.")
        return cls(document["work"], document["movement_name"], document["movement_number"])
