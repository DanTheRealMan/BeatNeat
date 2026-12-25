"""0.9.9: the program that works beside the window has one name on screen, "background server".

Home, Review and Activity called it the "automation server" and the take-over questions the
"automation API server", while the tool pages, the writing question and the hand-over of writing
said "background server". The status icon called it the "BeatNeat server". The old names stay only
where they are an id, a file name or a part of the documentation of the API, the command line and
MCP. A new exception belongs in ``DOCUMENTED`` or ``IDS``, with its reason.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from beatneat.automation.writer_readiness import _plain_writer
from beatneat.db.writer_lease import LeaseHolder

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src" / "beatneat"
OLD = re.compile(
    r"\bautomation\s+(?:API\s+)?servers?\b|\bAPI\s+servers?\b|\bBeatNeat\s+servers?\b",
    re.IGNORECASE,
)
# The API, the command line and MCP: what a program or a terminal answers, and their own Help page.
DOCUMENTED = {
    "application/accuracy_report.py": "the operation's `runs_in`",
    "application/manifest_schedule.py": "the operation's `runs_in`",
    "automation/call_client.py": "`beatneat automation call`",
    "automation/drain_client.py": "`beatneat automation drain`",
    "automation/interface_map.py": "the operation reference",
    "automation/playback_bridge.py": "the MCP playback bridge",
    "automation/service.py": "the descriptions of the operations",
    "cli.py": "the command line",
    "ui/documentation_ai_examples.py": "the Help page about AI apps and scripts",
}
# The installer's own texts are decided apart from the application's.
INSTALLER = {"installer/native_backup.py": "the title when the server can't start at sign-in"}
# Stored, compared or written as a file name; ``LeaseHolder.program`` names the first on screen.
IDS = {
    "automation API server": "the lease row's kind",
    "{} automation server": "the sign-in shortcut's name",
    "BeatNeat automation server.lnk": "the sign-in shortcut",
    "MP3 Cleaner automation server.lnk": "the sign-in shortcut of earlier versions",
}
TRANSLATED = {
    "de": r"Automatisierungsserver|BeatNeat-Server",
    "fr": r"serveurs?\s+(?:\w+\s+)?d.automatisation|serveurs?\s+(?:de\s+)?BeatNeat",
    "es": r"servidor(?:es)?\s+(?:\w+\s+)?de\s+automatización|servidor(?:es)?\s+(?:de\s+)?BeatNeat",
}


def _texts(tree: ast.Module) -> Iterator[tuple[int, str]]:
    """Every string of a module but its docstrings; an f-string's values are ``{}``."""

    skip: set[int] = set()
    joined: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr):
            skip.add(id(node.value))
        elif isinstance(node, ast.JoinedStr):
            parts = []
            for part in node.values:
                skip.add(id(part))
                parts.append(str(part.value) if isinstance(part, ast.Constant) else "{}")
            joined.append((node.lineno, "".join(parts)))
    yield from joined
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
            yield node.lineno, node.value


def test_no_text_on_screen_uses_an_old_name() -> None:
    found: list[str] = []
    files: set[str] = set()
    installer: set[str] = set()
    ids: set[str] = set()
    for path in sorted(SOURCE.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        if "server" not in source:
            continue
        name = path.relative_to(SOURCE).as_posix()
        for line, text in _texts(ast.parse(source)):
            if not OLD.search(text):
                continue
            if text in IDS:
                ids.add(text)
            elif name in DOCUMENTED and (name != "automation/service.py" or "Safety:" in text):
                files.add(name)
            elif name in INSTALLER:
                installer.add(name)
            else:
                found.append(f"{name}:{line}: {text[:120]}")
    assert found == []
    # An exception nobody needs any more leaves the lists.
    assert files == set(DOCUMENTED) and ids == set(IDS) and installer == set(INSTALLER)


def test_no_picture_or_browser_page_uses_an_old_name() -> None:
    assets = [
        path
        for path in (SOURCE / "assets").rglob("*")
        if path.suffix in {".html", ".js", ".svg", ".css"}
    ]
    assert len(assets) > 5
    assert [path.name for path in assets if OLD.search(path.read_text(encoding="utf-8"))] == []


@pytest.mark.parametrize("language", sorted(TRANSLATED))
def test_no_translation_uses_an_old_name(language: str) -> None:
    old = re.compile(TRANSLATED[language], re.IGNORECASE)
    catalog = (ROOT / "translations" / f"{language}.po").read_text(encoding="utf-8")
    texts = [line for line in catalog.splitlines() if line.startswith("msg")]
    assert len(texts) > 10_000
    assert [line for line in texts if old.search(line) or OLD.search(line)] == []


def test_a_person_reads_the_name_and_the_database_keeps_the_kind() -> None:
    server = LeaseHolder("automation API server", 4242, "neon-atlas:4242:cafe")
    assert server.kind == "automation API server"
    assert server.describe() == "background server (process 4242, neon-atlas:4242:cafe)"
    assert _plain_writer(server) == "Another background server elsewhere"
    window = LeaseHolder("desktop app", 7, "neon-atlas:7:cafe")
    assert window.describe() == "desktop app (process 7, neon-atlas:7:cafe)"
