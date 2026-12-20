"""Credit fields a write manages without disturbing what it does not change (0.7.51).

Composer, producer and publisher are written only when a write sets them (``ManagedID3Values``:
``None`` keeps the field as the file has it). Until 0.7.51 a set value replaced the whole field:
the ID3 writer replaced the involved-people list (TIPL, and IPLS of an ID3v2.3 tag) with the
producer alone, so every other role in it (engineer, mix, DJ-mix, arranger ...) was lost, and every
writer collapsed several producer (or composer, or label) values into one. The approval routes set
these fields to the file's own value when research proposes none, so most of those writes did not
even change the value they replaced.

The rules every writer follows now:

- a set value that equals what the reader already reads from the file (``credit_unchanged``)
  leaves the field's frames or keys exactly as they are;
- a changed producer replaces only the producer entries: in an involved-people list the other
  role/person pairs stay in order (``replace_role_entries``), and the new value is written as one
  entry per person when it is the readers' own "; " join of distinct names (``credit_entries``),
  so it reads back exactly as written;
- removing a role's entries removes only them, and the list itself only when nothing else is left.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

CREDIT_SEPARATOR = "; "
PRODUCER_ROLE = "producer"


def credit_entries(value: str) -> tuple[str, ...]:
    """The persons a managed credit value names, the inverse of the readers' "; " join.

    The readers join a field's distinct values with "; " (``tag_support.joined_text``,
    ``id3_reader._involved_people``). A value that is exactly such a join of two or more distinct,
    non-blank, unpadded names is written as one entry per name; any other value (one name, a value
    with doubled names or another separator) is written as it is, as one entry. Either way the
    field reads back as ``value``.
    """

    parts = value.split(CREDIT_SEPARATOR)
    if (
        len(parts) > 1
        and all(part and part == part.strip() for part in parts)
        and len(set(parts)) == len(parts)
    ):
        return tuple(parts)
    return (value,)


def credit_unchanged(current: str | None, managed: str | None) -> bool:
    """Whether a set credit value is what the reader already reads (``None`` is never set)."""

    return managed is not None and current == managed


def is_role(role: object, wanted: str) -> bool:
    """Whether an involved-people role names ``wanted`` (the readers' rule: stripped, any case)."""

    return str(role).strip().casefold() == wanted.casefold()


def replace_role_entries(
    people: Iterable[Sequence[object]], role: str, persons: Sequence[str]
) -> list[list[str]]:
    """The involved-people pairs with only ``role``'s entries replaced by ``persons``.

    Every other pair keeps its role and person text and its position. The new entries take the
    place of the first entry of the role, with that entry's own spelling of the role ("Producer"
    stays "Producer"); without one they are appended. Empty ``persons`` removes the role's entries
    and nothing else.
    """

    result: list[list[str]] = []
    inserted = False
    for pair in people:
        if len(pair) >= 2 and is_role(pair[0], role):
            if not inserted:
                result.extend([str(pair[0]), name] for name in persons)
                inserted = True
            continue
        result.append([str(item) for item in pair])
    if not inserted:
        result.extend([role, name] for name in persons)
    return result


def other_role_entries(people: Iterable[Sequence[object]], role: str) -> list[list[str]]:
    """The pairs of every role but ``role``, in order (what a ``role`` write must keep)."""

    return [
        [str(item) for item in pair]
        for pair in people
        if not (len(pair) >= 2 and is_role(pair[0], role))
    ]
