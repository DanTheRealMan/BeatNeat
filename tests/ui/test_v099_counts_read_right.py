"""0.9.9: a count reads "1 track" or "3 tracks", never "3 track(s)" or "1 tracks".

The tools, their status lines and the rows Activity shows of them said "Preview 3 entrys",
"Restored 1 tracks" and "12 direct update(s)". Everything is synthetic.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from beatneat.automation import plex_sync_coverage
from beatneat.automation.plex_removed_folders import PlexFolderRescan
from beatneat.messages import Message
from beatneat.ui import plex_sync_controller, tool_run_labels
from beatneat.ui import review_messages as words
from beatneat.ui.tool_catalog import ADAPTERS

SOURCE = Path(words.__file__).resolve().parents[1]
_OPEN = re.compile(r"\w\((?:s|es)\)")
# Not a count beside a name: a rule's code, the words of stored measurements and of the settings'
# conflict check (their readers match them), and a setting's help.
_OTHERS = {
    "duplicate_explanations.py",
    "integrity_recheck_dialog.py",
    "documentation_workspace.py",
    "genres_mood_map.py",
    "rule_names.py",
}


def _texts(path: Path) -> Iterator[str]:
    """The texts of the f-strings of one file, without the values in them."""

    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.JoinedStr):
            yield "".join(
                str(part.value) if isinstance(part, ast.Constant) else "0" for part in node.values
            )


def test_no_window_text_leaves_the_plural_open() -> None:
    found = [
        f"{path.name}: {text}"
        for path in sorted((SOURCE / "ui").glob("*.py"))
        if path.name not in _OTHERS
        for text in _texts(path)
        if _OPEN.search(text)
    ]
    assert not found, "\n".join(found)


def test_a_text_with_two_forms_uses_them() -> None:
    texts = [message for message in vars(words).values() if isinstance(message, Message)]
    wrong = [
        message.context
        for message in texts
        if message.plural
        and (_OPEN.search(message.text + message.plural) or "entrys" in message.plural)
    ]
    assert not wrong


@pytest.mark.parametrize(
    ("message", "values", "one", "two"),
    [
        (words.TOOL_SERVER_ENTRY_COUNT, {}, "Preview 1 entry", "Preview 2 entries"),
        (
            words.COVERS_WRITE_RESTORED_TRACKS,
            {},
            "Restored 1 track from its verified backup.",
            "Restored 2 tracks from their verified backups.",
        ),
        (
            words.AUDIO_TEMPO_CONFIRM_COUNT,
            {"omitted": 0},
            "Write the reviewed tags to 1 track. 0 left out.",
            "Write the reviewed tags to 2 tracks. 0 left out.",
        ),
        (
            words.RECOVER_COMPLETED,
            {},
            "Auto Deduplicate completed · 1 duplicate file moved to recoverable storage.",
            "Auto Deduplicate completed · 2 duplicate files moved to recoverable storage.",
        ),
    ],
)
def test_one_and_two(message: Message, values: dict[str, int], one: str, two: str) -> None:
    assert (message(n=1, **values), message(n=2, **values)) == (one, two)


def test_the_status_line_of_a_plex_sync_names_every_count() -> None:
    line = plex_sync_controller.counts_line
    assert line(2, 1, 0, 0) == (
        "Plex Sync verified · 2 direct updates · 1 root scan · 0 artwork refreshes · "
        "0 library fallback scans"
    )
    assert line(1, 0, 1, 0, still=1, failed=2) == (
        "Plex Sync finished, but 1 track still needs you · 1 direct update · 0 root scans · "
        "1 artwork refresh · 0 library fallback scans · 2 request failures"
    )
    assert line(0, 0, 0, 0, failed=1).startswith("Plex Sync finished · 0 direct updates")


def test_the_rows_of_activity_about_plex_count_right() -> None:
    said = plex_sync_coverage.received_note(scans=1, updates=2, refreshes=1, failed=1)
    assert said.startswith(
        " Before that Plex accepted 1 scan, 2 direct metadata updates, 1 artwork refresh."
        " 1 request to Plex failed."
    )
    summary = cast(Any, PlexFolderRescan)._summary
    counts = SimpleNamespace(folder_count=1, path_count=1, scan_count=1)
    assert summary({"kind": "restored", "status": "verified", **vars(counts)}) == (
        "Plex rescan of 1 folder of 1 restored file: 1 scan; Plex lists it."
    )
    counts = SimpleNamespace(folder_count=2, path_count=3, scan_count=2)
    assert summary({"kind": "removed", "status": "verified", **vars(counts)}) == (
        "Plex rescan of 2 folders of 3 removed files: 2 scans; Plex no longer lists them."
    )


def test_every_preview_button_counts_its_rows_right() -> None:
    nouns = {str(getattr(adapter, "noun", "change")) for adapter in ADAPTERS.values()}
    for noun in sorted(nouns):
        label = tool_run_labels.preview_count(3, noun)
        assert not re.search(r"[^aeiou]ys\b|(?:s|x|ch|sh)s\b", label), label
