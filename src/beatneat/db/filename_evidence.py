"""How the rename journal stores what a Rename confirmed (``filename_rename_events``, 0.9.2).

One event holds at most :data:`EVIDENCE_LIMIT` characters. The usual form names every song with
its full paths, its library root and its backup, so about 165 songs filled it. A larger Rename is
stored in a short form: each folder stands once in ``folders`` and the songs name it by number.

Nothing is left out. :func:`unpacked` gives back the very same evidence, character by character,
and :func:`stored` checks that before anything is written; so every reader, every check of a
recovery and every Undo work on the usual form. The short form depends on the evidence alone: an
Undo writes what its Rename wrote.

A damaged short form says so in plain words (:data:`UNREADABLE`) and names no file. The lists go
on with the other entries; its Undo and its recovery refuse.
"""

from __future__ import annotations

import json
from typing import Any, Final, cast

EVIDENCE_LIMIT: Final = 131_072
# ``,"member_index":255`` is added to the same evidence for each song.
_INDEX_ROOM: Final = 32
_SHORT: Final = "short_form"
# What an entry says whose record is damaged.
UNREADABLE: Final = (
    "BeatNeat can't read its record of this Rename. So it can't undo the Rename or finish it."
)
_DAMAGED: Final = (AttributeError, IndexError, KeyError, RecursionError, TypeError, ValueError)
_BACKUPS: Final = ("backup_paths", "companion_backup_paths")

type _Payload = dict[str, object]


class EvidenceTooLargeError(ValueError):
    """The evidence of a Rename does not fit one journal event, not even in the short form."""


class UnreadableEvidenceError(ValueError):
    """The stored short form is damaged."""

    def __init__(self) -> None:
        super().__init__(UNREADABLE)


def stored(payload: _Payload) -> str:
    """``payload`` as one event stores it."""

    plain = _text(payload)
    if _size(payload) <= EVIDENCE_LIMIT:
        return plain
    short = _packed(payload)
    if _size(short) > EVIDENCE_LIMIT:
        raise EvidenceTooLargeError("Filename transaction evidence is not bounded.")
    if _unpacked(short) != payload:
        raise ValueError("Filename transaction evidence has no short form.")
    return _text(short)


def plan_fits(document: str) -> bool:
    """Whether one event can hold this ``plan_document``, in its usual or in its short form."""

    if len(document) <= EVIDENCE_LIMIT:
        return True
    short = document if _short_plan(document) else _packed({"plan_document": document})
    return len(short if isinstance(short, str) else str(short["plan_document"])) <= EVIDENCE_LIMIT


def unpacked(payload: _Payload) -> _Payload:
    """The evidence in its usual form, whichever form is stored. A damaged one gets a plan
    without songs, and ``unreadable`` says why."""

    try:
        return _unpacked(payload)
    except _DAMAGED:
        return {**payload, "plan_document": "{}", "unreadable": UNREADABLE}


def _unpacked(payload: _Payload) -> _Payload:
    plan = _short_plan(payload.get("plan_document"))
    if plan is None:
        return payload
    folders = _folders(plan)
    document = _usual_plan(plan)
    result = {**payload, "plan_document": document}
    names = _usual_backups(json.loads(document))
    for key in _BACKUPS:
        if key in payload:
            result[key] = [
                folders[folder] + (names[key][index] if file == 0 else file)
                for index, (folder, file) in enumerate(cast(list[list[Any]], payload[key]))
            ]
    return result


def unpacked_plan(document: str) -> str:
    """A stored ``plan_document`` in its usual form. UnreadableEvidenceError: it is damaged."""

    plan = _short_plan(document)
    if plan is None:
        return document
    try:
        return _usual_plan(plan)
    except _DAMAGED as exc:
        raise UnreadableEvidenceError from exc


def _usual_plan(plan: dict[str, Any]) -> str:
    folders = _folders(plan)
    members = []
    for row in plan["members"]:
        member = {**_unpacked_move(row, folders), "library_root": folders[row[7]]}
        if len(row) > 8:
            member["companions"] = [
                {**_unpacked_move(item, folders, member), **item[7]} for item in row[8]
            ]
        members.append(member)
    rest = {key: value for key, value in plan.items() if key not in ("folders", _SHORT)}
    return _text({**rest, "members": members})


def _unpacked_move(
    row: list[Any], folders: list[str], song: dict[str, Any] | None = None
) -> dict[str, Any]:
    folder, name, size, modified, digest, target_folder, target = row[:7]
    if isinstance(name, list) and song is not None:
        name = _stem(song["source"]["path"]) + name[0]
    if isinstance(target, list) and song is not None:
        target = _stem(song["target_path"]) + target[0]
    return {
        "source": {
            "path": folders[folder] + name,
            "size_bytes": size,
            "modified_time_ns": modified,
            "sha256_hex": digest,
        },
        "target_path": folders[target_folder] + (name if target == 0 else target),
    }


def _packed(payload: _Payload) -> _Payload:
    plan = json.loads(str(payload["plan_document"]))
    folders: list[object] = []
    numbers: dict[str, int] = {}

    def number(folder: str) -> int:
        """Each folder by its parent folder and its own name."""

        if folder not in numbers:
            parent, name = _split(folder[:-1])
            entry = [number(parent), name + folder[-1:]] if parent else folder
            numbers[folder] = len(folders)
            folders.append(entry)
        return numbers[folder]

    def moved(move: dict[str, Any], song: dict[str, Any] | None = None) -> list[object]:
        """Two folders and two names. 0: the new name is the old one. A list: a lyrics file has
        the name of its song, and this ending."""

        source = move["source"]
        row: list[object] = [source["size_bytes"], source["modified_time_ns"], source["sha256_hex"]]
        old, new = _split(source["path"]), _split(move["target_path"])
        names: list[object] = [old[1], 0 if new[1] == old[1] else new[1]]
        if song is not None:
            for index, (name, path) in enumerate(
                ((old[1], song["source"]["path"]), (new[1], song["target_path"]))
            ):
                stem = _stem(path)
                if stem and name.startswith(stem):
                    names[index] = [name[len(stem) :]]
        return [number(old[0]), names[0], *row, number(new[0]), names[1]]

    rows = []
    for member in plan["members"]:
        row = [*moved(member), number(member["library_root"])]
        if "companions" in member:
            row.append(
                [
                    [
                        *moved(item, member),
                        {key: item[key] for key in ("shared_folder", "copy") if key in item},
                    ]
                    for item in member["companions"]
                ]
            )
        rows.append(row)
    result = dict(payload)
    names = _usual_backups(plan)
    for key in _BACKUPS:
        if key in payload:
            places: list[list[object]] = []
            for index, path in enumerate(cast(list[str], payload[key])):
                folder, name = _split(path)
                usual = index < len(names[key]) and name == names[key][index]
                places.append([number(folder), 0 if usual else name])
            result[key] = places
    result["plan_document"] = _text({**plan, "members": rows, "folders": folders, _SHORT: 1})
    return result


def _folders(plan: dict[str, Any]) -> list[str]:
    found: list[str] = []
    for entry in plan["folders"]:
        found.append(entry if isinstance(entry, str) else found[entry[0]] + entry[1])
    return found


def _split(path: str) -> tuple[str, str]:
    cut = max(path.rfind("\\"), path.rfind("/")) + 1
    return path[:cut], path[cut:]


def _stem(path: str) -> str:
    return _split(path)[1].rpartition(".")[0]


def _usual_backups(plan: dict[str, Any]) -> dict[str, list[str]]:
    """The names ``filename_rename`` gives the backups, unless a name is too long for that: the
    songs are numbered first, then their lyrics and images."""

    songs = plan["members"]
    moves = [*songs, *(move for song in songs for move in song.get("companions", ()))]
    names = [
        f"{index:04d}-{_split(move['source']['path'])[1]}"
        for index, move in enumerate(moves, start=1)
    ]
    return dict(zip(_BACKUPS, (names[: len(songs)], names[len(songs) :]), strict=True))


def _short_plan(document: object) -> dict[str, Any] | None:
    if not isinstance(document, str) or f'"{_SHORT}":1' not in document:
        return None
    plan = json.loads(document)
    return plan if isinstance(plan, dict) and plan.get(_SHORT) == 1 else None


def _size(payload: _Payload) -> int:
    shared = {name: value for name, value in payload.items() if name != "member_index"}
    return len(_text(shared)) + _INDEX_ROOM


def _text(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


__all__ = [
    "EVIDENCE_LIMIT",
    "UNREADABLE",
    "EvidenceTooLargeError",
    "UnreadableEvidenceError",
    "plan_fits",
    "stored",
    "unpacked",
    "unpacked_plan",
]
