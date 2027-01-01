"""One boundary for Plex item edits. Preserve wire values, including absent overrides."""

import copy
import json
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, unquote, urlencode

from sqlalchemy.exc import SQLAlchemyError

from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    _safe_identifier,
    normalize_plex_path,
)
from beatneat.db import plex_fields as history
from beatneat.db.engine import SessionFactory
from beatneat.db.plex_fields import State, Target

_TYPES = {"artist": 8, "album": 9, "track": 10}
_PARENTS = {"album.title": "parentTitle", "artist.title": "grandparentTitle"}
_TAGS = {"genre", "mood", "collection", "label"}
Query = list[tuple[str, str | int]]


def _invalid() -> PlexIntegrationError:
    from beatneat.ui.messages_tools_plex import PLEX_LOCK_UNCONFIRMED

    return PlexIntegrationError(PLEX_LOCK_UNCONFIRMED())


def _value(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or "\x00" in value:
        raise _invalid()
    return value


def _tags(values: Collection[str]) -> str:
    return json.dumps(sorted(values), ensure_ascii=False)


def _read(
    client: PlexClient,
    library: str,
    kind: str,
    item: str,
    fields: Collection[str],
    path: str = "",
    expected: Mapping[str, str] | None = None,
) -> tuple[Target, dict[str, State]]:
    key = _safe_identifier(item, "item")
    # An unrestricted item read retains Field.name and Field.locked. A catalog row lacks them.
    container = client._container(f"/library/metadata/{key}?skipRefresh=1")
    items = container.get("Metadata")
    if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
        raise _invalid()
    data = items[0]
    section = data.get("librarySectionID", container.get("librarySectionID"))
    if str(data.get("ratingKey")) != key or data.get("type") != kind or str(section) != library:
        raise _invalid()
    if kind == "track":
        media = data.get("Media")
        if not isinstance(media, list):
            raise _invalid()
        paths = []
        for medium in media:
            if not isinstance(medium, dict) or not isinstance(medium.get("Part"), list):
                raise _invalid()
            for part in medium["Part"]:
                if not isinstance(part, dict):
                    raise _invalid()
                paths.append(_value(part.get("file")))
        paths.sort()
        if (
            not paths
            or not all(paths)
            or (path and normalize_plex_path(path) not in {normalize_plex_path(p) for p in paths})
        ):
            raise _invalid()
        identity = json.dumps(paths, ensure_ascii=False)
    else:
        identity = _value(data.get("guid"))
        if not identity:
            raise _invalid()
    locks: dict[str, bool] = {}
    entries = data.get("Field", [])
    if not isinstance(entries, list):
        raise _invalid()
    for entry in entries:
        if not isinstance(entry, dict) or not (name := _value(entry.get("name"))) or name in locks:
            raise _invalid()
        flag = str(entry.get("locked")).lower()
        if flag not in {"0", "1", "true", "false"}:
            raise _invalid()
        locks[name] = flag in {"1", "true"}
    values: dict[str, State] = {}
    for field in fields:
        if field in _TAGS:
            tags = data.get(field.title(), [])
            if not isinstance(tags, list) or any(
                not isinstance(t, dict) or not t.get("tag") for t in tags
            ):
                raise _invalid()
            value = _tags([_value(t["tag"]) for t in tags])
        else:
            value = _value(data.get(_PARENTS.get(field, field)))
        # Plex hides a sort title equal to the artist name. A missing, unlocked
        # sort title is an inherited default and must be restored as an empty override.
        if field == "titleSort" and field not in data and locks.get(field):
            value = _value(data.get("title"))
        if expected and field in expected:
            # The comparison can show Plex's year when the date override is blank.
            shown = value
            if field == "originallyAvailableAt" and not value and data.get("year") is not None:
                shown = str(data["year"])
            if shown != expected[field]:
                raise _invalid()
        values[field] = value, locks.get(field, False)
    machine = client.status().machine_identifier
    if not machine or machine == "unknown":
        raise _invalid()
    return Target(machine, library, kind, key, identity), values


def _put(client: PlexClient, library: str, query: Query) -> None:
    section = _safe_identifier(library, "library")
    client._command("PUT", f"/library/sections/{section}/all?{urlencode(query)}")


@dataclass(frozen=True)
class Recorder:
    factory: SessionFactory
    operation: str
    owner: str
    path: str
    expected: Mapping[str, str] | None

    def send(self, client: PlexClient, library: str, query: Query) -> None:
        params = dict(query)
        kind = next(k for k, n in _TYPES.items() if params["type"] == n)
        item = str(params["id"])
        fields = {k.rsplit(".", 1)[0] for k in params if k.endswith((".value", ".locked"))}
        target, before = _read(client, library, kind, item, fields, self.path, self.expected)
        wanted: dict[str, State] = {}
        for field in sorted(fields):
            prior, locked = before[field]
            value = str(params.get(field + ".value", prior))
            if field in _TAGS:
                removed = params.get(field + "[].tag.tag-")
                if removed is not None:
                    taken = {unquote(tag) for tag in str(removed).split(",")}
                    value = _tags([tag for tag in json.loads(prior) if tag not in taken])
                else:
                    value = _tags([str(v) for k, v in query if k.startswith(field + "[")])
                    if not set(json.loads(prior)) <= set(json.loads(value)):
                        raise _invalid()
            wanted[field] = value, bool(params.get(field + ".locked", locked))
        try:
            ids = history.start(self.factory, self.operation, self.owner, target, before, wanted)
        except (SQLAlchemyError, ValueError) as error:
            raise _invalid() from error
        _put(client, library, query)
        current, values = _read(client, library, kind, item, fields)
        if current != target:
            raise _invalid()
        history.observe(self.factory, ids, "read", values)
        if any(values[field] != value for field, value in wanted.items() if field not in _PARENTS):
            raise _invalid()


def recording(
    client: PlexClient,
    factory: SessionFactory,
    operation: str,
    *,
    owner: str = "",
    path: str = "",
    expected: Mapping[str, str] | None = None,
) -> PlexClient:
    """Scope the recorder to this call. A worker must never inherit another sync's receipt."""
    local = copy.copy(client)
    local.field_recorder = Recorder(factory, operation, owner, path, expected)
    return local


def _restore_query(
    kind: str, key: str, prior: Mapping[str, State], now: Mapping[str, State]
) -> Query:
    query: Query = [("type", _TYPES[kind]), ("id", _safe_identifier(key, "item"))]
    if kind == "track":
        query.append(("includeExternalMedia", 1))
    for field, (value, lock) in prior.items():
        if field in _TAGS:
            added = set(json.loads(now[field][0])) - set(json.loads(value))
            if added:
                query.append(
                    (field + "[].tag.tag-", ",".join(quote(v, safe="") for v in sorted(added)))
                )
        else:
            query.append((field + ".value", value))
        if field not in _PARENTS:
            query.append((field + ".locked", int(lock)))
    return query


def undo_fields(
    factory: SessionFactory,
    client: PlexClient,
    library: str,
    operation: str,
    *,
    by_owner: bool = False,
    only_path: str = "",
    only_item: str = "",
    only_fields: Collection[str] | None = None,
    only_added_tags: Collection[str] | None = None,
) -> dict[str, Any]:
    """Recheck every field independently, except Plex's inseparable album and artist pair."""
    rows = history.edits(factory, operation, by_owner=by_owner)
    groups: dict[Target, list[dict[str, Any]]] = {}
    sent = 0
    restored: list[dict[str, str]] = []
    left: list[dict[str, str]] = []
    for row in rows:
        if (only_item and row["item"] != only_item) or (
            only_fields is not None and row["field"] not in only_fields
        ):
            continue
        target = Target(row["server"], row["library"], row["kind"], row["item"], row["identity"])
        groups.setdefault(target, []).append(row)
    for target, changes in groups.items():
        ids: dict[str, int] = {}
        prior: dict[str, State] = {}
        details = {
            r["field"]: {"item": target.item, "kind": target.kind, "field": r["field"]}
            for r in changes
        }
        try:
            if target.library != library:
                raise _invalid()
            current, now = _read(client, library, target.kind, target.item, details, only_path)
            if current != target:
                raise _invalid()
            for row in changes:
                field = row["field"]
                if (
                    row["attempted"]
                    or row["newer"]
                    or (row["actual"], row["actual_lock"]) != now[field]
                    or (row["wanted_value"], row["wanted_lock"]) != now[field]
                ):
                    continue
                if only_added_tags is not None:
                    # A restored copy may have received its own tags in the
                    # same edit. Never undo more than this carry contributed.
                    if field not in _TAGS:
                        continue
                    added = set(json.loads(now[field][0])) - set(json.loads(row["before_value"]))
                    if added != set(only_added_tags):
                        continue
                ids[field] = row["id"]
                prior[field] = row["before_value"], bool(row["before_lock"])
            if "artist.title" in details and not _PARENTS.keys() <= ids.keys():
                for name in _PARENTS:
                    ids.pop(name, None)
                    prior.pop(name, None)
            if ids:
                query = _restore_query(target.kind, target.item, prior, now)
                # The trigger also prevents races, retries of uncertain writes and supersession.
                history.observe(factory, ids, "undo", now)
                _put(client, library, query)
                sent += 1
                checked, back = _read(client, library, target.kind, target.item, ids)
                if checked != target:
                    raise _invalid()
                history.observe(factory, ids, "restored", back)
                for name in ids:
                    if back[name] == prior[name]:
                        restored.append(details.pop(name))
        except (PlexIntegrationError, ValueError, SQLAlchemyError, OSError):
            pass
        left.extend(details.values())
    return {
        "operation_id": operation,
        "restored": restored,
        "left": left,
        "unknown": not groups,
        "sent": sent,
        "status": "attention" if left or not groups else "undone",
    }
