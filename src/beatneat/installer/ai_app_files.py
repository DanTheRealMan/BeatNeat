"""Change a server entry in an AI app's settings file, and nothing else in it (0.8.67).

* **Only the entry's own text changes.** Comments, the order, the layout, long numbers, the line
  ends and a byte order mark stay as they are. The result is read again and compared with what it
  has to say before it replaces the file. A file written in a way this can't change is left alone.
* **What the app saves at the same moment wins.** The new file changes places with the old one in
  one step, so what was really replaced can be looked at. If the app had saved meanwhile, its file
  goes back and the change is worked out again from it.
* **A file with two names (a hard link) or without write permission is left alone.** A symbolic
  link is followed: people keep their settings in another folder that way.

Standard library only: setup runs it before BeatNeat's packages exist.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import stat
import sys
import tempfile
import time
import tomllib
from codecs import BOM_UTF8
from collections.abc import Callable, Mapping
from contextlib import suppress
from pathlib import Path
from typing import Any, Final, Literal

type Format = Literal["json", "toml"]
# The fields to set in an entry (its other fields stay), or None to remove the entry.
type Changes = Mapping[str, Mapping[str, Any] | None]
type Plan = Callable[[Mapping[str, Any]], Changes]

FIELD: Final[Mapping[Format, str]] = {"json": "mcpServers", "toml": "mcp_servers"}
_MAXIMUM_BYTES: Final = 32 * 1024 * 1024
_ATTEMPTS: Final = 5
# An app empties its file before it writes it again: look twice before calling it new.
_SETTLES_IN: Final = 0.3


class UnreadableSettings(ValueError):
    """The app's settings can't be read or aren't what its guide describes."""


class LeftAlone(OSError):
    """The file could be read, but not be changed safely. ``strerror`` says why."""

    def __init__(self, reason: str) -> None:
        super().__init__(None, reason)


class ExchangeUnavailable(LeftAlone):
    """This drive cannot atomically return the file it replaces."""

    def __init__(self, reason: str = "this drive cannot safely exchange the two files") -> None:
        super().__init__(reason)


class RecoveryRequired(LeftAlone):
    """A settings file has been displaced and must stay available for recovery."""

    def __init__(self, path: Path) -> None:
        super().__init__(
            "BeatNeat could not check or restore the app's save. Close the app and "
            f"compare its settings with the recovery copy at {path}"
        )


def read_servers(kind: Format, path: Path) -> dict[str, Any]:
    """The server entries of one settings file; none when the file doesn't exist."""

    return _servers(kind, _document(kind, _read(path) or b""))


def change_servers(kind: Format, path: Path, plan: Plan) -> bool:
    """Change the entries ``plan`` names, worked out from the file as it is now.

    Returns whether the file was changed.
    """

    target = Path(os.path.realpath(path))
    for _ in range(_ATTEMPTS):
        before = _read(target)
        if before is not None and not before.strip():
            time.sleep(_SETTLES_IN)
            if _read(target) != before:
                continue
        document = _document(kind, before or b"")
        servers = _servers(kind, document)
        changes = {
            name: fields
            for name, fields in plan(servers).items()
            if (name in servers if fields is None else not _has(servers.get(name), fields))
        }
        if not changes:
            return False
        for name, fields in changes.items():
            if fields is None:
                del servers[name]
            else:
                servers[name] = {**_fields(servers.get(name)), **fields}
        wanted = {**document, FIELD[kind]: servers}
        after = _edited(kind, before or b"", changes)
        if _without_empty(kind, _document(kind, after)) != _without_empty(kind, wanted):
            raise UnreadableSettings(path.name)
        target.parent.mkdir(parents=True, exist_ok=True)
        if _put(target, before, after):
            return True
    raise LeftAlone("the app is saving it right now; try again in a moment")


def _has(entry: object, fields: Mapping[str, Any]) -> bool:
    found = _fields(entry)
    return all(name in found and found[name] == value for name, value in fields.items())


def _fields(entry: object) -> Mapping[str, Any]:
    return entry if isinstance(entry, Mapping) else {}


def _without_empty(kind: Format, document: Mapping[str, Any]) -> dict[str, Any]:
    """The last entry's removal may leave an empty list of servers or none."""

    field = FIELD[kind]
    return {name: value for name, value in document.items() if name != field or value}


# -- reading --------------------------------------------------------------------------------------


def _read(path: Path) -> bytes | None:
    try:
        if path.stat().st_size > _MAXIMUM_BYTES:
            raise UnreadableSettings(path.name)
        return path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise UnreadableSettings(path.name) from error


def _once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """An object without double keys: nobody could say which of them counts."""

    document = dict(pairs)
    if len(document) != len(pairs):
        raise ValueError("A key appears twice.")
    return document


def _document(kind: Format, content: bytes) -> dict[str, Any]:
    try:
        text = content.decode("utf-8-sig")
        if not text.strip():
            return {}
        document = (
            tomllib.loads(text) if kind == "toml" else json.loads(text, object_pairs_hook=_once)
        )
    except (ValueError, RecursionError) as error:
        raise UnreadableSettings(kind) from error
    if not isinstance(document, dict):
        raise UnreadableSettings(kind)
    return document


def _servers(kind: Format, document: Mapping[str, Any]) -> dict[str, Any]:
    servers = document.get(FIELD[kind], {})
    if not isinstance(servers, dict):
        raise UnreadableSettings(kind)
    return dict(servers)


def _edited(kind: Format, before: bytes, changes: Changes) -> bytes:
    text = before.decode("utf-8-sig")
    mark = BOM_UTF8 if before.startswith(BOM_UTF8) else b""
    try:
        edited = _edit_toml(text, changes) if kind == "toml" else _edit_json(text, changes)
    except (ValueError, IndexError) as error:
        raise UnreadableSettings(kind) from error
    return mark + edited.encode("utf-8")


# -- JSON -----------------------------------------------------------------------------------------

_DECODER: Final = json.JSONDecoder()


class _Object:
    """Where the members of one JSON object stand in the text: name, its start, value's span."""

    def __init__(self, text: str, start: int) -> None:
        self.text, self.start = text, start
        self.members: dict[str, tuple[int, int, int]] = {}
        at = self._skip(start + 1)
        while text[at] != "}":
            name, after = _DECODER.raw_decode(text, at)
            value = self._skip(self._skip(after) + 1)
            _value, end = _DECODER.raw_decode(text, value)
            self.members[name] = (at, value, end)
            at = self._skip(end)
            if text[at] == ",":
                at = self._skip(at + 1)
        self.end = at

    def _skip(self, at: int) -> int:
        while self.text[at] in " \t\r\n":
            at += 1
        return at

    def without(self, name: str) -> str:
        names = list(self.members)
        place = names.index(name)
        start, _value, end = self.members[name]
        if place + 1 < len(names):
            end = self.members[names[place + 1]][0]
        elif place:
            start = self.members[names[place - 1]][2]
        else:
            start, end = self.start + 1, self.end
        return self.text[:start] + self.text[end:]

    def with_value(self, name: str, value: object) -> str:
        """The text with this member set, laid out like the members around it."""

        if name in self.members:
            _start, at, end = self.members[name]
            margin = self._margin(at) if "\n" in self.text[at:end] else None
            return self.text[:at] + self._laid_out(value, margin) + self.text[end:]
        label = json.dumps(name, ensure_ascii=False)
        if self.members:
            first = min(start for start, _value, _end in self.members.values())
            last = max(end for _start, _value, end in self.members.values())
            gap = self.text[self.start + 1 : first]
            margin = gap.rpartition("\n")[2] if "\n" in gap else None
            entry = f",{gap}{label}:{'' if margin is None and not gap else ' '}"
            return self.text[:last] + entry + self._laid_out(value, margin) + self.text[last:]
        outer = self._margin(self.start)
        if outer is None and self.text.strip() != "{}":
            entry = f"{label}: {self._laid_out(value, None)}"
            return self.text[: self.start + 1] + entry + self.text[self.end :]
        inner = (outer or "") + self._unit()
        entry = self._line_end() + inner + f"{label}: " + self._laid_out(value, inner)
        close = self._line_end() + (outer or "")
        return self.text[: self.start + 1] + entry + close + self.text[self.end :]

    def _laid_out(self, value: object, margin: str | None) -> str:
        """``margin``: the indentation of the value's line; None keeps it on one line."""

        if margin is None or not isinstance(value, dict | list):
            return json.dumps(value, ensure_ascii=False)
        laid_out = json.dumps(value, ensure_ascii=False, indent=self._unit())
        return laid_out.replace("\n", self._line_end() + margin)

    def _margin(self, at: int) -> str | None:
        """The indentation of the line ``at`` stands in; None in a file written in one line."""

        if "\n" not in self.text[: self.text.rindex("}")]:
            return None
        line = self.text[self.text.rfind("\n", 0, at) + 1 : at]
        return line[: len(line) - len(line.lstrip())]

    def _unit(self) -> str:
        found = re.search(r"\n([ \t]+)\"", self.text)
        return found.group(1) if found else "  "

    def _line_end(self) -> str:
        return "\r\n" if "\r\n" in self.text else "\n"


def _edit_json(text: str, changes: Changes) -> str:
    if not text.strip():
        text = "{}\n"
    for name, fields in changes.items():
        top = _Object(text, text.index("{"))
        if FIELD["json"] not in top.members:
            if fields is not None:
                text = top.with_value(FIELD["json"], {name: dict(fields)})
            continue
        servers = _Object(text, top.members[FIELD["json"]][1])
        if fields is None:
            text = servers.without(name)
        elif name not in servers.members or text[servers.members[name][1]] != "{":
            text = servers.with_value(name, dict(fields))
        else:
            for field, value in fields.items():
                top = _Object(text, text.index("{"))
                servers = _Object(text, top.members[FIELD["json"]][1])
                entry = _Object(text, servers.members[name][1])
                if (
                    field not in entry.members
                    or _DECODER.raw_decode(text, entry.members[field][1])[0] != value
                ):
                    text = entry.with_value(field, value)
    return text


# -- TOML -----------------------------------------------------------------------------------------


def _header(line: str) -> list[str] | None:
    """The names of a table's header line, ``None`` for any other line."""

    if not line.lstrip().startswith("["):
        return None
    try:
        found: Any = tomllib.loads(line.strip() + "\n")
    except ValueError:
        return None
    names: list[str] = []
    while found:
        if isinstance(found, list):
            found = found[0]
            continue
        name, found = next(iter(found.items()))
        names.append(name)
    return names


def _edit_toml(text: str, changes: Changes) -> str:
    line_end = "\r\n" if "\r\n" in text else "\n"
    for name, fields in changes.items():
        lines = text.splitlines(keepends=True)
        place = next(
            (at for at, line in enumerate(lines) if _header(line) == [FIELD["toml"], name]), None
        )
        if fields is None:
            text = _without_table(lines, name)
        elif place is None:
            block = [f"[{FIELD['toml']}.{_toml_name(name)}]", *_assignments(fields)]
            # The last comment, spaces and blank lines belong to the original document.
            if text and not text.endswith("\n"):
                text += line_end
            text += line_end.join(block) + line_end
        else:
            text = _with_fields(lines, place, fields, line_end)
    return text


def _toml_name(name: str) -> str:
    return name if re.fullmatch(r"[A-Za-z0-9_-]+", name) else json.dumps(name, ensure_ascii=False)


def _toml_value(value: object) -> str:
    """A JSON text is a valid TOML value, except for an object and ``null``."""

    if isinstance(value, Mapping):
        inside = ", ".join(f"{_toml_name(key)} = {_toml_value(one)}" for key, one in value.items())
        return "{ " + inside + " }" if inside else "{}"
    if isinstance(value, list):
        return "[" + ", ".join(map(_toml_value, value)) + "]"
    if not isinstance(value, str | int | float):
        raise ValueError("This value can't be written again.")
    return json.dumps(value, ensure_ascii=False)


def _assignments(fields: Mapping[str, Any]) -> list[str]:
    return [f"{_toml_name(name)} = {_toml_value(value)}" for name, value in fields.items()]


def _without_table(lines: list[str], name: str) -> str:
    """The lines without this server's tables. What stands above the next table belongs to it."""

    kept: list[str] = []
    above: list[str] = []
    inside = False
    for line in lines:
        header = _header(line)
        if header is not None:
            ours = header[:2] == [FIELD["toml"], name]
            if inside and not ours:
                kept += above
            inside, above = ours, []
            if ours:
                continue
        if not inside:
            kept.append(line)
        elif not line.strip() or line.lstrip().startswith("#"):
            above.append(line)
        else:
            above = []
    return "".join(kept + above)


def _with_fields(lines: list[str], place: int, fields: Mapping[str, Any], line_end: str) -> str:
    """Set these fields in the table whose header stands at ``place``."""

    end = next(
        (at for at in range(place + 1, len(lines)) if _header(lines[at]) is not None), len(lines)
    )
    kept: list[str] = []
    at = place + 1
    while at < end:
        length = _assigned(lines[at:end], fields)
        if length:
            at += length
        else:
            kept.append(lines[at])
            at += 1
    new = [line + line_end for line in _assignments(fields)]
    head = lines[: place + 1]
    if not head[-1].endswith("\n"):
        head[-1] += line_end
    return "".join([*head, *new, *kept, *lines[end:]])


def _assigned(lines: list[str], fields: Mapping[str, Any]) -> int:
    """How many lines the assignment of one of these fields takes; 0 when none starts here."""

    if "=" not in lines[0] or lines[0].lstrip().startswith("#"):
        return 0
    for length in range(1, len(lines) + 1):
        try:
            found = tomllib.loads("".join(lines[:length]))
        except ValueError:
            continue
        return length if set(found) & set(fields) else 0
    return 0


# -- replacing ------------------------------------------------------------------------------------


def _access(info: os.stat_result) -> tuple[int, int, int]:
    return info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)


def _keep_access(fd: int, original: os.stat_result, platform: str) -> None:
    """Set the displaced file's access on our own open file before exchanging it."""
    if platform == "win32":
        # ReplaceFileW below merges security information and fails on merge errors.
        return
    owner, group, mode = _access(original)
    reason = "cannot keep the file's owner, group and permissions"
    change_owner = getattr(os, "fchown", None)
    change_mode = getattr(os, "fchmod", None)
    if change_owner is None or change_mode is None:
        raise ExchangeUnavailable(reason)
    try:
        if _access(os.fstat(fd))[:2] != (owner, group):
            change_owner(fd, owner, group)
        # A change of ownership can clear mode bits. Set and verify them last.
        change_mode(fd, mode)
        actual = _access(os.fstat(fd))
    except OSError as error:
        raise ExchangeUnavailable(reason) from error
    if actual != (owner, group, mode):
        raise ExchangeUnavailable(reason)


def _put(target: Path, before: bytes | None, after: bytes) -> bool:
    """Put ``after`` in place of ``before``. False: the app saved something else meanwhile, and
    that is what stands there."""

    if before is not None:
        facts = target.stat()
        if facts.st_nlink > 1:
            raise LeftAlone("it has a second name, a hard link, that would go its own way")
        if not facts.st_mode & stat.S_IWUSR:
            raise LeftAlone("it is read-only")
    # After the exchange this name can hold the only copy of the app's own save.
    handle, name = tempfile.mkstemp(prefix=f"{target.name}.recover-", dir=target.parent)
    staged = Path(name)
    discard = True
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(after)
            stream.flush()
            if before is not None:
                _keep_access(stream.fileno(), facts, sys.platform)
            os.fsync(stream.fileno())
        if before is None:
            return _publish_new(staged, target)
        put, expected = after, before
        for attempt in range(_ATTEMPTS):
            # An exception can interrupt the handoff even after the native call has
            # published our file. Keep the displaced name unless we know it is ours.
            discard = False
            if not _exchange(staged, target):
                discard = attempt == 0
                raise ExchangeUnavailable
            displaced = staged.lstat()
            if not stat.S_ISREG(displaced.st_mode) or displaced.st_nlink != 1:
                raise RecoveryRequired(staged)
            replaced = staged.read_bytes()
            if replaced == expected:
                # A writer can keep the original open across the exchange and save
                # in place without first truncating it. Give that save the same
                # chance to win as one observed on the first read.
                time.sleep(0.1)
                replaced = staged.read_bytes()
            current = staged.lstat()
            if not os.path.samestat(displaced, current) or current.st_nlink != 1:
                raise RecoveryRequired(staged)
            if replaced == expected and (attempt or _access(current) == _access(facts)):
                discard = True
                return attempt == 0
            # The app had saved this in between, so it goes back, unless it saved again.
            put, expected = replaced, put
        raise RecoveryRequired(staged)
    except RecoveryRequired:
        discard = False
        raise
    except OSError as error:
        if not discard:
            raise RecoveryRequired(staged) from error
        raise
    finally:
        if discard:
            with suppress(OSError):
                staged.unlink(missing_ok=True)


def _publish_new(staged: Path, target: Path) -> bool:
    """Give the file its name only while nothing has it."""

    try:
        if sys.platform == "win32":
            os.rename(staged, target)
        else:
            os.link(staged, target)
    except FileExistsError:
        return False
    except OSError:
        if target.exists():
            return False
        raise ExchangeUnavailable from None
    return True


def _exchange(staged: Path, target: Path) -> bool:
    """``target`` gets the staged content, and ``staged`` what stood at ``target``, in one step.
    False where the system or the drive has no such step."""

    if sys.platform != "win32":
        return _exchange_posix(staged, target, sys.platform)
    # ReplaceFile also keeps the file's permissions and its date of creation.
    replaced = staged.with_name(staged.name + ".old")
    native = ctypes.WinDLL("kernel32", use_last_error=True)
    done = native.ReplaceFileW(str(target), str(staged), str(replaced), 0, None, None)
    if not done:
        code = ctypes.get_last_error()
        if replaced.exists():
            if target.exists():
                raise RecoveryRequired(replaced)
            try:
                os.rename(replaced, target)
            except OSError as error:
                raise RecoveryRequired(replaced) from error
        if code in {1, 50, 120}:  # invalid function, unsupported, not implemented
            return False
        raise ctypes.WinError(code)
    try:
        # Never replace a file that took the vacated name meanwhile.
        os.rename(replaced, staged)
    except OSError as error:
        raise RecoveryRequired(replaced) from error
    return True


def _exchange_posix(staged: Path, target: Path, platform: str) -> bool:
    one, two = os.fsencode(staged), os.fsencode(target)
    swap = 2  # RENAME_EXCHANGE on Linux, RENAME_SWAP on macOS
    try:
        native = ctypes.CDLL(None, use_errno=True)
        if platform == "linux":
            at_fdcwd = -100
            return bool(native.renameat2(at_fdcwd, one, at_fdcwd, two, swap) == 0)
        return bool(platform == "darwin" and native.renamex_np(one, two, swap) == 0)
    except (AttributeError, OSError):
        return False


__all__ = [
    "FIELD",
    "Changes",
    "ExchangeUnavailable",
    "Format",
    "LeftAlone",
    "Plan",
    "RecoveryRequired",
    "UnreadableSettings",
    "change_servers",
    "read_servers",
]
