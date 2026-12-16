"""What a WebAssembly component creates when it is instantiated: its memories, tables and instances.

wasmtime's store limits bound each linear memory and table on its own, and count memories,
tables and instances. To hold a plugin to one memory budget in all, the engine needs to know how
many memories the component creates, so that it can give each an equal part of the budget and
refuse a component that would create more. :func:`resources` reads the component's binary once,
without running or compiling anything: every core instantiation, at any depth, adds the memories
and tables its module defines (not the ones it imports), and every component instantiation adds
what its component instantiates. Anything it cannot resolve to a definition (an imported or
re-exported module) makes the count unknown, and the engine then assumes the most it allows.

Standard library only: the plugin-host child runs this file inside the sandbox.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

MAGIC: Final = b"\x00asm"
COMPONENT_VERSION: Final = b"\x0d\x00\x01\x00"
MODULE_VERSION: Final = b"\x01\x00\x00\x00"
# A component nested deeper than this, or instantiating more than this, is refused.
MAX_DEPTH: Final = 16
MAX_INSTANTIATIONS: Final = 100_000

_CORE_MODULE_SORT: Final = 0x11
_COMPONENT_SORT: Final = 0x04


class ComponentFormatError(ValueError):
    """The component's binary is not what the component model's binary format describes."""


@dataclass(frozen=True, slots=True)
class Resources:
    """What instantiating a component creates: ``None`` where it cannot be counted."""

    memories: int | None
    tables: int | None
    instances: int | None
    # The largest starting size of one memory, in bytes (what the memory needs to start).
    largest_memory_bytes: int | None = None

    def memory_needed_bytes(self) -> int | None:
        """What the component needs to start under an equal-parts budget: as many parts as it
        has memories, each as large as its largest memory's starting size."""

        if self.memories is None or self.largest_memory_bytes is None:
            return None
        return self.memories * self.largest_memory_bytes


class _Reader:
    def __init__(self, data: bytes, start: int = 0, end: int | None = None) -> None:
        self.data = data
        self.at = start
        self.end = len(data) if end is None else end

    def done(self) -> bool:
        return self.at >= self.end

    def byte(self) -> int:
        if self.at >= self.end:
            raise ComponentFormatError("The component ends early.")
        value = self.data[self.at]
        self.at += 1
        return value

    def u32(self) -> int:
        result = shift = 0
        for _ in range(5):
            value = self.byte()
            result |= (value & 0x7F) << shift
            if not value & 0x80:
                if result > 0xFFFFFFFF:
                    raise ComponentFormatError("A number in the component is too large.")
                return result
            shift += 7
        raise ComponentFormatError("A number in the component is too long.")

    def s33(self) -> int:
        result = shift = 0
        for _ in range(5):
            value = self.byte()
            result |= (value & 0x7F) << shift
            shift += 7
            if not value & 0x80:
                if value & 0x40:
                    result -= 1 << shift
                return result
        raise ComponentFormatError("A number in the component is too long.")

    def skip(self, size: int) -> None:
        if size < 0 or self.at + size > self.end:
            raise ComponentFormatError("The component ends early.")
        self.at += size

    def name(self) -> None:
        self.skip(self.u32())

    def u64(self) -> int:
        result = shift = 0
        for _ in range(10):
            value = self.byte()
            result |= (value & 0x7F) << shift
            if not value & 0x80:
                return result
            shift += 7
        raise ComponentFormatError("A number in the component is too long.")


_PAGE: Final = 64 * 1024


@dataclass(slots=True)
class _Count:
    memories: int = 0
    tables: int = 0
    instances: int = 0
    largest_memory_bytes: int = 0

    def add(self, other: _Count, times: int = 1) -> None:
        self.memories += other.memories * times
        self.tables += other.tables * times
        self.instances += other.instances * times
        if times:
            self.largest_memory_bytes = max(self.largest_memory_bytes, other.largest_memory_bytes)


def _memory_minimum(reader: _Reader) -> int:
    """One memory type's starting size in bytes (``limits``: 32- or 64-bit, shared or not)."""

    flags = reader.byte()
    if flags not in range(8):
        raise ComponentFormatError("A memory in the component is not one this version reads.")
    wide = bool(flags & 0x04)
    minimum = reader.u64() if wide else reader.u32()
    if flags & 0x01:
        _maximum = reader.u64() if wide else reader.u32()
    return minimum * _PAGE


# A core module or a component in an index space: what instantiating it creates, or None when
# it is not defined here (imported, re-exported from an instance).
_Entry = _Count | None


def _module_definitions(data: bytes, start: int, end: int) -> _Count:
    """The memories and tables a core module defines (its imports not counted)."""

    reader = _Reader(data, start, end)
    if data[start : start + 8] != MAGIC + MODULE_VERSION:
        raise ComponentFormatError("A core module in the component is not a WebAssembly module.")
    reader.skip(8)
    count = _Count(instances=1)
    while not reader.done():
        section = reader.byte()
        size = reader.u32()
        body = reader.at
        reader.skip(size)
        if section == 4:
            count.tables += _Reader(data, body, body + size).u32()
        elif section == 5:
            memories = _Reader(data, body, body + size)
            for _ in range(memories.u32()):
                count.memories += 1
                count.largest_memory_bytes = max(
                    count.largest_memory_bytes, _memory_minimum(memories)
                )
    return count


def _skip_sortidx(reader: _Reader) -> tuple[int, int, int]:
    """A component ``sortidx``: (sort, core sort or -1, index)."""

    sort = reader.byte()
    core = reader.byte() if sort == 0x00 else -1
    return sort, core, reader.u32()


def _skip_valtype(reader: _Reader) -> None:
    reader.s33()


def _skip_externdesc(reader: _Reader) -> tuple[int, int]:
    """An ``externdesc``: (sort, core sort or -1)."""

    sort = reader.byte()
    if sort == 0x00:
        core = reader.byte()
        reader.u32()
        return sort, core
    if sort in (0x01, 0x04, 0x05):
        reader.u32()
    elif sort == 0x02:
        if reader.byte() == 0x00:
            reader.u32()
        else:
            _skip_valtype(reader)
    elif sort == 0x03:
        if reader.byte() == 0x00:
            reader.u32()
    else:
        raise ComponentFormatError("The component imports or exports an unknown kind of item.")
    return sort, -1


def _skip_extern_name(reader: _Reader) -> None:
    kind = reader.byte()
    if kind not in (0x00, 0x01):
        raise ComponentFormatError("A name in the component is not one this version reads.")
    reader.name()
    if kind == 0x01:
        reader.name()


def _component(
    data: bytes,
    start: int,
    end: int,
    outer: tuple[tuple[list[_Entry], list[_Entry]], ...],
    depth: int,
) -> _Count | None:
    """What instantiating the component in ``data[start:end]`` creates, or None (unknown)."""

    if depth > MAX_DEPTH:
        raise ComponentFormatError("The component nests components too deeply.")
    if data[start : start + 8] != MAGIC + COMPONENT_VERSION:
        raise ComponentFormatError("The plugin is not a WebAssembly component.")
    reader = _Reader(data, start + 8, end)
    modules: list[_Entry] = []
    components: list[_Entry] = []
    scopes = ((modules, components), *outer)
    total = _Count()
    unknown = False
    while not reader.done():
        section = reader.byte()
        size = reader.u32()
        body = reader.at
        reader.skip(size)
        items = _Reader(data, body, body + size)
        if section == 1:
            modules.append(_module_definitions(data, body, body + size))
        elif section == 4:
            components.append(_component(data, body, body + size, scopes, depth + 1))
        elif section == 2:
            for _ in range(items.u32()):
                kind = items.byte()
                if kind == 0x00:
                    index = items.u32()
                    for _arg in range(items.u32()):
                        items.name()
                        if items.byte() != 0x12:
                            raise ComponentFormatError("A core instantiation argument is unknown.")
                        items.u32()
                    entry = modules[index] if index < len(modules) else None
                    if entry is None:
                        unknown = True
                    else:
                        total.add(entry)
                elif kind == 0x01:
                    for _export in range(items.u32()):
                        items.name()
                        items.byte()
                        items.u32()
                else:
                    raise ComponentFormatError("A core instance in the component is unknown.")
        elif section == 5:
            for _ in range(items.u32()):
                kind = items.byte()
                if kind == 0x00:
                    index = items.u32()
                    for _arg in range(items.u32()):
                        items.name()
                        _skip_sortidx(items)
                    entry = components[index] if index < len(components) else None
                    if entry is None:
                        unknown = True
                    else:
                        total.add(entry)
                elif kind == 0x01:
                    for _export in range(items.u32()):
                        _skip_extern_name(items)
                        _skip_sortidx(items)
                else:
                    raise ComponentFormatError("An instance in the component is unknown.")
        elif section == 6:
            for _ in range(items.u32()):
                sort = items.byte()
                core = items.byte() if sort == 0x00 else -1
                target = items.byte()
                if target in (0x00, 0x01):
                    items.u32()
                    items.name()
                    resolved: _Entry = None
                elif target == 0x02:
                    count, index = items.u32(), items.u32()
                    if count >= len(scopes):
                        raise ComponentFormatError("An outer alias leaves the component.")
                    space = scopes[count][0] if core == _CORE_MODULE_SORT else scopes[count][1]
                    resolved = space[index] if index < len(space) else None
                else:
                    raise ComponentFormatError("An alias in the component is unknown.")
                if sort == 0x00 and core == _CORE_MODULE_SORT:
                    modules.append(resolved)
                elif sort == _COMPONENT_SORT:
                    components.append(resolved)
        elif section == 10:
            for _ in range(items.u32()):
                _skip_extern_name(items)
                sort, core = _skip_externdesc(items)
                if sort == 0x00 and core == _CORE_MODULE_SORT:
                    modules.append(None)
                elif sort == _COMPONENT_SORT:
                    components.append(None)
        elif section == 11:
            for _ in range(items.u32()):
                _skip_extern_name(items)
                sort, core, index = _skip_sortidx(items)
                if items.byte() == 0x01:
                    _skip_externdesc(items)
                if sort == 0x00 and core == _CORE_MODULE_SORT:
                    modules.append(modules[index] if index < len(modules) else None)
                elif sort == _COMPONENT_SORT:
                    components.append(components[index] if index < len(components) else None)
        if total.instances > MAX_INSTANTIATIONS:
            raise ComponentFormatError("The component instantiates too much.")
    return None if unknown else total


def resources(data: bytes) -> Resources:
    """What instantiating the component ``data`` creates (``None`` where it is unknown);
    :class:`ComponentFormatError` when the binary is not a component."""

    try:
        count = _component(data, 0, len(data), (), 0)
    except IndexError as exc:
        raise ComponentFormatError("The component refers to an item it does not hold.") from exc
    if count is None:
        return Resources(None, None, None)
    return Resources(count.memories, count.tables, count.instances, count.largest_memory_bytes)


__all__ = ["ComponentFormatError", "Resources", "resources"]
