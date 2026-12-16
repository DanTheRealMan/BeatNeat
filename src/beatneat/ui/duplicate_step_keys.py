"""Duplicates' Step through keys (0.8.59): the same key does the same thing as in Review.

Review decides with A (approve), K (keep as is), S (skip), J and P (the next and the previous
proposal) and U (undo the decision) (``ui/review_keys.py``). Step through has the same actions
under the same keys:

* **A** keeps the suggested copy, Step through's approval of the group's suggestion (Enter does
  the same, as before); **1** to **9** keep another copy instead;
* **S** skips the group (it waits under Skipped);
* **J** opens the next group and **P** the previous one (before 0.8.59 J was the previous group,
  the opposite of Review);
* **U** undoes the latest choice (Ctrl+Z does the same, as before);
* **K** follows Review's K key setting: with Previous proposal it opens the previous group, as K
  does in Review. With Keep as is (the default) it does nothing here: Step through has no "keep
  as is", and a key never does something different in Duplicates than in Review.

The keys Review has no action for are Step through's own: N (not duplicates), Space (play), X
(switch copies) and Esc (back to the groups). The Help panel's Duplicates topic lists these keys
(``help_topics.TOPIC_KEYS``) and the step bar's buttons and position line show them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True, slots=True)
class StepKey:
    """One Step through key: the keys as Help shows them, the Qt key sequences that trigger
    it, the action the workspace emits, and what it does."""

    keys: tuple[str, ...]
    sequences: tuple[str, ...]
    action_id: str
    action: str


STEP_KEYS: Final[tuple[StepKey, ...]] = (
    StepKey(
        ("A",),
        ("A", "Return", "Enter"),
        "keep",
        "Step through: keep the suggested copy, as Approve in Review (Enter does the same)",
    ),
    StepKey(
        ("1-9",),
        tuple(str(number) for number in range(1, 10)),
        "digit",
        "Step through: keep copy 1 to 9 instead",
    ),
    StepKey(("S",), ("S",), "skip", "Step through: skip the group; it waits under Skipped"),
    StepKey(("J",), ("J",), "next", "Step through: the next group"),
    StepKey(("P",), ("P",), "previous", "Step through: the previous group"),
    StepKey(
        ("K",),
        ("K",),
        "k_key",
        "Step through: the previous group when Review's K key setting is Previous proposal",
    ),
    StepKey(
        ("U",),
        ("U", "Ctrl+Z"),
        "undo",
        "Step through: undo the latest choice (Ctrl+Z does the same)",
    ),
    StepKey(("N",), ("N",), "exclude", "Step through: not duplicates, keep two copies apart"),
    StepKey(("Space",), ("Space",), "play", "Step through: play the copy you listen to"),
    StepKey(("X",), ("X",), "switch", "Step through: switch to the next copy at the same place"),
    StepKey(("Esc",), ("Esc",), "back", "Step through: back to the groups"),
)

# The step bar's position line (its tooltip): every key in one sentence each.
STEP_KEYS_HINT: Final = (
    "A or Enter keeps the suggested copy, as Approve in Review. 1 to 9 keep another copy. "
    "S skips. J opens the next group and P the previous one. U or Ctrl+Z undoes a choice. "
    "N marks copies as not duplicates. Space plays and X switches copies. Esc returns to the "
    "table."
)


def step_sequences() -> tuple[tuple[str, str], ...]:
    """Every (Qt key sequence, action) pair; a digit's action is the digit itself."""

    pairs: list[tuple[str, str]] = []
    for key in STEP_KEYS:
        for sequence in key.sequences:
            pairs.append((sequence, sequence if key.action_id == "digit" else key.action_id))
    return tuple(pairs)


__all__ = ["STEP_KEYS", "STEP_KEYS_HINT", "StepKey", "step_sequences"]
