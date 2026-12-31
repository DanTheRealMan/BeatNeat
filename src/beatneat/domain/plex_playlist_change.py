"""One ordered Plex playlist change. Only a submitted request can explain a difference."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from beatneat.domain.plex_playlist_carry import CarryPlan

type Pair = tuple[int, str]
type Order = list[Pair]


class UnexplainedChange(ValueError):
    """No further automatic request is safe."""


def pairs(rows: Sequence[Pair]) -> Order:
    return [(item, key) for item, key in rows]


def target(before: Order, plan: CarryPlan, key: str) -> Order:
    """Zero reserves the exact position whose item ID only Plex can supply."""
    wanted = before.copy()
    index = 0 if plan.move_to_top else len(before)
    if plan.anchor_item_id is not None:
        index = [item for item, _ in before].index(plan.anchor_item_id) + 1
    wanted.insert(index, (0, key))
    return [pair for pair in wanted if pair[0] != plan.remove_item_id]


def restore_target(before: Order, live: Order) -> Order:
    """Reuse surviving identities. Plex assigns new IDs to removed songs, even repeats."""
    present = set(live)
    return [(i if (i, key) in present else 0, key) for i, key in before]


@dataclass(frozen=True)
class Request:
    action: str
    item: int
    key: str
    after: int | None = None

    def result(self, base: Order) -> Order:
        if self.action not in {"move", "remove"}:
            raise UnexplainedChange
        result = base.copy()
        result.remove((self.item, self.key))
        if self.action == "move":
            index = 0 if self.after is None else [i for i, _ in result].index(self.after) + 1
            result.insert(index, (self.item, self.key))
        return result


def difference(base: Order, wanted: Order) -> Request | None:
    """Add before removing. Position each addition before dropping its stand-in."""
    if base == wanted:
        return None
    for item, key in wanted:
        if not item:
            return Request("add", 0, key)
    retain = set(wanted)
    if not retain.issubset(base):
        raise UnexplainedChange
    current = [pair for pair in base if pair in retain]
    for n, (item, key) in enumerate(wanted):
        if current[n] != (item, key):
            # Leave the stale entry in place until the new one is immediately after it.
            at = base.index(current[n])
            return Request("move", item, key, base[at - 1][0] if at else None)
    item, key = next(pair for pair in base if pair not in retain)
    return Request("remove", item, key)


def unconfirmed_add(place: dict[str, Any]) -> bool:
    return (place.get("request") or {}).get("action") == "add"


def record_addition(place: dict[str, Any], live: Order) -> None:
    """Only the immediate read after a successful Add can supply its new entry ID."""
    key = place["request"]["key"]
    if (
        not unconfirmed_add(place)
        or not live
        or live[-1][0] <= 0
        or live[-1][1] != key
        or live[:-1] != pairs(place["base"])
    ):
        raise UnexplainedChange
    wanted = pairs(place["wanted"])
    wanted[wanted.index((0, key))] = live[-1]
    place.update(wanted=wanted, added=live[-1][0], base=live)
    place.pop("request")
    place.pop("retry", None)


def accept(place: dict[str, Any], live: Order) -> bool:
    """A pending Add has no known ID, even if the order looks unchanged."""
    if unconfirmed_add(place):
        raise UnexplainedChange
    base = pairs(place["base"])
    if base == live:
        return False
    request = Request(**place["request"])
    if request.result(base) != live:
        raise UnexplainedChange
    place["base"] = live
    place.pop("request")
    place.pop("retry", None)
    return True
