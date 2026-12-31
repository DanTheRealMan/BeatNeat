"""Extract and check the offline message trial. No external gettext tools required.

The reviewed PO subset has one JSON-quoted UTF-8 string per line and stable contextual
order. The compiler only accepts the exact English sources, notes and plural rules.

0.9.9: the tool pages' texts are declared in ``ui/messages_tools_*.py`` (``TOOL_FILES``), so that
several people can add texts without sharing a file. Such a text may wait for its translation: it
shows in English, and ``waiting`` names it until all three drafts have it.
"""

from __future__ import annotations

import argparse
import json
import re
import struct
from collections.abc import Mapping
from gettext import GNUTranslations
from importlib import import_module
from io import BytesIO
from pathlib import Path

from beatneat.messages import LANGUAGES, RESOURCES, Message, valid_form
from beatneat.ui import review_messages

if __package__:
    from .message_inventory import PAGE_FILES, TOOL_FILES, check_inventory
else:
    from message_inventory import PAGE_FILES, TOOL_FILES, check_inventory

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "translations"
TEMPLATE = SOURCES / "beatneat.pot"
Entries = dict[str, tuple[str, Message]]
PLURALS = {
    "de": "nplurals=2; plural=(n != 1);",
    "fr": "nplurals=3; plural=(n == 0 || n == 1 ? 0 : n % 1000000 == 0 ? 2 : 1);",
    "es": "nplurals=3; plural=(n == 1 ? 0 : n != 0 && n % 1000000 == 0 ? 2 : 1);",
}


def _tool_files() -> dict[str, str]:
    """Which tool file declares a text, by the text's name. A name belongs to one file. A page's
    own file has names of its own (``messages_home.ADD``)."""

    files = {name: name.partition(".")[0] for name, _msg in _page_texts()}
    for module in TOOL_FILES:
        for name, msg in vars(import_module(f"beatneat.ui.{module}")).items():
            if not isinstance(msg, Message):
                continue
            if name in files or getattr(review_messages, name, None) is not msg:
                raise ValueError(f"{name}: {module} and another message file declare it")
            files[name] = module
    return files


def _page_texts() -> list[tuple[str, Message]]:
    return [
        (f"{module}.{name}", msg)
        for module in PAGE_FILES
        for name, msg in vars(import_module(f"beatneat.ui.{module}")).items()
        if isinstance(msg, Message)
    ]


def extract(*, everything: bool = False) -> Entries:
    """Extract declarations as data, never rendering the messages at import time.

    The tool texts that still wait for their translation are left out unless ``everything``."""

    entries = _declared()
    if everything:
        return entries
    pending = set(waiting(entries))
    return {key: entry for key, entry in entries.items() if key not in pending}


def waiting(entries: Entries | None = None) -> tuple[str, ...]:
    """The contexts of the tool texts that no draft has yet (the join translates them)."""

    entries = _declared() if entries is None else entries
    files = _tool_files()
    drafts = "".join(
        (SOURCES / f"{language}.po").read_text(encoding="utf-8") for language in LANGUAGES
    )
    known = set(re.findall(r"^msgctxt (.+)$", drafts, re.MULTILINE))
    return tuple(
        key
        for key, (name, _msg) in sorted(entries.items())
        if name in files and _quote(key) not in known
    )


def _declared() -> Entries:
    entries: Entries = {}
    for name, msg in (*vars(review_messages).items(), *_page_texts()):
        if not isinstance(msg, Message):
            continue
        key = msg.context
        if (
            not key
            or key in entries
            or not msg.note.strip()
            or not valid_form(msg.text, msg.fields)
            or (msg.plural and not valid_form(msg.plural, msg.fields))
            or not set(msg.fields.values()) <= {"text", "number", "date"}
        ):
            raise ValueError(f"{name}: duplicate or invalid declaration")
        entries[key] = (name, msg)
    return entries


def _quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _header(language: str) -> str:
    return (
        f"Language: {language}\nContent-Type: text/plain; charset=UTF-8\n"
        f"Plural-Forms: {PLURALS[language]}\n"
    )


def _source(name: str, msg: Message, files: Mapping[str, str]) -> str:
    lines = [
        f"#. {msg.note}",
        f"#: src/beatneat/ui/{files.get(name, 'review_messages')}.py:{name.rpartition('.')[2]}",
        f"msgctxt {_quote(msg.context)}",
        f"msgid {_quote(msg.text)}",
    ]
    if msg.plural:
        lines.append(f"msgid_plural {_quote(msg.plural)}")
    return "\n".join(lines)


def template(entries: Entries) -> str:
    files = _tool_files()
    parts = ['msgid ""\nmsgstr "Content-Type: text/plain; charset=UTF-8\\n"']
    for name, msg in (entries[key] for key in sorted(entries)):
        forms = 'msgstr[0] ""\nmsgstr[1] ""' if msg.plural else 'msgstr ""'
        fields = ", ".join(f"{key}={kind}" for key, kind in sorted(msg.fields.items()))
        args = f"#. Arguments: {fields}\n" if fields else ""
        parts.append(f"{args}{_source(name, msg, files)}\n{forms}")
    return "\n\n".join(parts) + "\n"


def _binary(rows: dict[bytes, bytes]) -> bytes:
    """GNU MO revision zero, little endian, sorted originals, no optional hash table."""

    size = len(rows)
    start = 28 + 16 * size
    header = struct.pack("<7I", 0x950412DE, 0, size, 28, 28 + 8 * size, 0, 0)
    offsets = bytearray()
    data = bytearray()
    keys = sorted(rows)
    for block in (keys, [rows[key] for key in keys]):
        for word in block:
            offsets.extend(struct.pack("<2I", len(word), start + len(data)))
            data.extend(word + b"\0")
    return header + offsets + data


def compile_po(language: str, text: str, entries: Entries) -> bytes:
    blocks = text.rstrip("\n").split("\n\n")
    header = _header(language)
    if (
        blocks[0] != f'# Draft for native review only.\nmsgid ""\nmsgstr {_quote(header)}'
        or len(blocks) != len(entries) + 1
    ):
        raise ValueError(f"{language}: incomplete catalog or incorrect header")
    rows = {b"": header.encode()}
    files = _tool_files()
    for key, block in zip(sorted(entries), blocks[1:], strict=True):
        name, msg = entries[key]
        prefix = _source(name, msg, files) + "\n"
        if not block.startswith(prefix):
            raise ValueError(f"{language}: stale source, extra flag or missing context at {key}")
        lines = block.removeprefix(prefix).splitlines()
        count = (2 if language == "de" else 3) if msg.plural else 1
        if len(lines) != count:
            raise ValueError(f"{language}: missing or excess forms at {key}")
        forms = []
        for index, line in enumerate(lines):
            label = f"msgstr[{index}] " if msg.plural else "msgstr "
            if not line.startswith(label):
                raise ValueError(f"{language}: expected {label}at {key}")
            form = json.loads(line.removeprefix(label))
            if not isinstance(form, str) or not valid_form(form, msg.fields):
                raise ValueError(f"{language}: bad placeholders, markup or missing text at {key}")
            forms.append(form)
        source = f"{key}\x04{msg.text}"
        if msg.plural:
            source += "\0" + msg.plural
        rows[source.encode()] = "\0".join(forms).encode()
    data = _binary(rows)
    GNUTranslations(BytesIO(data))
    return data


def check_catalogs(entries: Entries, *, write: bool = False) -> None:
    outputs = {TEMPLATE: template(entries).encode()}
    for language in LANGUAGES:
        source = (SOURCES / f"{language}.po").read_text(encoding="utf-8")
        outputs[RESOURCES / f"{language}.mo"] = compile_po(language, source, entries)
    for path, data in outputs.items():
        if write:
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(data)
        elif not path.is_file() or path.read_bytes() != data:
            raise ValueError(f"Stale {path.name}. Run scripts/message_catalog.py --write.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--write", action="store_true")
    group.add_argument("--check", action="store_true")
    group.add_argument("--template", action="store_true")
    group.add_argument("--list-exceptions", action="store_true")
    group.add_argument("--record-exceptions", action="store_true")
    options = parser.parse_args()
    if options.list_exceptions or options.record_exceptions:
        lines = check_inventory(ROOT, record=options.record_exceptions)
        if options.list_exceptions:
            print("\n".join(lines))
        else:
            print(f"{len(lines)} legacy locations recorded.")
        return
    if options.template:
        TEMPLATE.write_bytes(template(extract(everything=True)).encode())
        return
    entries = extract()
    check_catalogs(entries, write=options.write)
    if options.check:
        check_inventory(ROOT)
    print(f"{len(entries)} messages, {len(LANGUAGES)} draft catalogs checked.")
    if pending := waiting():
        print(f"{len(pending)} tool texts wait for their translation: {', '.join(pending)}")


if __name__ == "__main__":
    main()
