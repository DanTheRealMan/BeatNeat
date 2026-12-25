"""0.9.9: the line about a check never denies the write above it.

Checks say what they read and add "Nothing was written.". Below "Repaired 2 files" that was a
contradiction, in Release IDs, Credits, Copied comments, Files named as another format and the
Kodi tasks of Media servers. The page they share takes the sentence away after a write or an Undo,
and a check that the person starts says it again. Everything is synthetic.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import nullcontext
from dataclasses import replace
from typing import Any

import pytest
from tests.ui.test_v099a_tool_page import _LabelTool, _Service
from tests.ui.test_v099a_tool_page_recheck import _Again
from tests.ui.tool_pages import apply, audit, idle, log, open_page

from beatneat.messages import Catalog, Message, load_catalog, using_catalog
from beatneat.ui import (
    messages_tools_audio,
    messages_tools_plex,
    messages_tools_shared,
    messages_tools_tags,
)
from beatneat.ui.tool_model import AuditOutcome
from beatneat.ui.tool_recheck import after_a_write

_SENTENCE = messages_tools_tags.RELEASE_IDS_NOTHING_WRITTEN
_MODULES = (messages_tools_audio, messages_tools_plex, messages_tools_shared, messages_tools_tags)
# What a check read: every message of the tools that says "Read ..." and "Nothing was written.".
_NOTES = {
    name: message
    for module in _MODULES
    for name, message in vars(module).items()
    if isinstance(message, Message)
    and message.text.startswith("Read ")
    and message.text.endswith("Nothing was written.")
}


@pytest.fixture(params=["en", "de", "fr", "es"])
def language(request: pytest.FixtureRequest) -> Iterator[str]:
    with nullcontext() if request.param == "en" else using_catalog(load_catalog(request.param)):
        yield request.param


def _note(message: Message) -> str:
    return message(**{name: 3 if kind == "number" else "Den" for name, kind in _fields(message)})


def _fields(message: Message) -> list[tuple[str, str]]:
    return [(name, str(kind)) for name, kind in message.fields.items()]


def _denies(text: str) -> bool:
    return _SENTENCE() in text or "Nothing was written" in text


def _says(note: str, tool: Any) -> Any:
    """``tool`` with a check that says ``note``."""

    checked = tool.audit

    def check(*arguments: Any, **options: Any) -> AuditOutcome:
        return replace(checked(*arguments, **options), read_note=note)

    tool.audit = check
    return tool


def test_the_sentence_goes_from_every_note_in_every_language(language: str) -> None:
    """A new note, or a translation in other words, must not slip through."""

    assert {"RELEASE_IDS_READ", "OTHER_FORMAT_READ", "KODI_COVERS_READ"} <= set(_NOTES)
    for name, message in _NOTES.items():
        note = _note(message)
        assert _denies(note), (name, note)
        left = after_a_write(note)
        assert left and left == left.strip() and "  " not in left, (name, left)
        assert not _denies(left) and note.startswith(left), (name, left)
        assert after_a_write(f"{note} 2 are gone.") == f"{left} 2 are gone."
    assert after_a_write("9 read") == "9 read" and after_a_write(_SENTENCE()) == ""


@pytest.mark.parametrize("name", sorted(_NOTES))
def test_after_a_write_or_an_undo_the_page_says_only_what_was_read(
    qtbot: Any, language: str, name: str
) -> None:
    note = _note(_NOTES[name])
    service = _Service(4)
    page, _specs = open_page(qtbot, service, _says(note, _Again()))
    audit(qtbot, page, 5)
    outcome = page._view.shell.outcome  # type: ignore[union-attr]
    assert note in page.note_label.text(), "a check that is only a check says so"

    apply(qtbot, page, ["track 0001"])
    assert outcome.isVisible() and outcome.message_label.text() == "Repaired 1 files."
    shown = page.note_label.text()
    assert after_a_write(note) in shown and not _denies(shown)
    page.undo_button.click()
    idle(qtbot, page, lambda: "undo op-1" in service.calls)
    assert after_a_write(note) in page.note_label.text() and not _denies(page.note_label.text())

    page.audit_button.click()
    idle(qtbot, page, lambda: service.calls.count("audit") == 2)
    assert note in page.note_label.text() and not outcome.isVisible()


class _Older(_LabelTool):
    """Synthetic: a tool of the older look, whose page checks everything after a write."""

    page_style = ""
    key = "example_older"


def test_the_check_that_the_older_page_runs_after_a_write(qtbot: Any, language: str) -> None:
    note = _note(messages_tools_tags.OTHER_FORMAT_READ)
    service = _Service(4)
    page, _specs = open_page(qtbot, service, _says(note, _Older()))
    audit(qtbot, page, 5)
    assert _denies(page.note_label.text())
    apply(qtbot, page, ["track 0001"])
    assert service.calls.count("audit") == 2, "by itself"
    assert after_a_write(note) in page.note_label.text() and not _denies(page.note_label.text())


def test_when_the_check_after_a_write_fails(qtbot: Any, language: str) -> None:
    """The write is done: neither the banner nor the steps may say that nothing was written."""

    service = _Service(4)
    page, _specs = open_page(qtbot, service, _Older())
    audit(qtbot, page, 5)
    written = service.fixed.update

    class Fixed(set[str]):
        def update(self, *others: Any) -> None:
            written(*others)
            service.fail = "audit"

    service.fixed = Fixed()
    apply(qtbot, page, ["track 0001"])
    assert service.calls.count("audit") == 2
    failed = page.message_label.text()
    assert "The folder is away." in failed and not _denies(failed)
    assert "Aucune écriture" not in failed, "the same in other words"
    assert "The audit did not finish: The folder is away." in log(page)
    assert "Nothing was written" not in log(page)

    page.audit_button.click()
    idle(qtbot, page, lambda: service.calls.count("audit") == 3)
    with using_catalog(Catalog("en")):
        assert "Nothing was written" in log(page), "true of a check that the person started"
