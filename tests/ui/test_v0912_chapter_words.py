"""0.9.12: what the pages say of the chapter marks of a song."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel
from tests.ui.measuring_pages import settle
from tests.ui.sound_pages import FakeSound, check_songs, journal, steps_page  # noqa: F401

from beatneat.config import UserSettings
from beatneat.domain.chapters import CUT_UNREADABLE, MovedChapters, cut_texts, lost_text
from beatneat.domain.sound_chain import SoundPlace
from beatneat.messages import LANGUAGES, load_catalog, using_catalog
from beatneat.ui import measuring_page as pages
from beatneat.ui.audio_trim_words import change_rows
from beatneat.ui.sound_words import goals, said_by_service

pytestmark = pytest.mark.usefixtures("journal")
_SAID = [
    *cut_texts(MovedChapters(shortened=1, gone=1)),
    *cut_texts(MovedChapters(shortened=3, gone=12)),
    lost_text(1),
    lost_text(14),
    CUT_UNREADABLE,
    "The chapter pictures make the new file about 102 MB larger, "
    "because an MP3 keeps a copy for each chapter.",
    "The chapter pictures take up more room than an MP3 can hold.",
    "A chapter mark comes too late for an M4A file.",
]


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("_POLL_MS", "_RETRY_MS"):
        monkeypatch.setattr(pages, name, 10)


@pytest.mark.parametrize("said", _SAID)
def test_a_sentence_about_marks_is_said_in_every_language(said: str) -> None:
    assert said_by_service(said) == said
    number = next((word for word in said.split() if word.isdigit()), "")
    for language in (*LANGUAGES, "pseudo"):
        with using_catalog(load_catalog(language)):
            assert said_by_service(said) != said and number in said_by_service(said)


def test_a_written_song_says_what_became_of_its_marks(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    write = FakeSound._write
    said = list(_SAID[2:4])

    def noted(self: FakeSound, asked: dict[str, Any]) -> dict[str, Any]:
        result = write(self, asked)
        return result | {"items": [item | {"notes": said} for item in result["items"]]}

    monkeypatch.setattr(FakeSound, "_write", noted)
    service = FakeSound()
    page = steps_page(qtbot, service, confirm=lambda _parent, _spec: True)
    page.resize(1240, 900)
    page.show()
    page.open_selection((Path(service.songs[0]["path"]),), UserSettings())
    page.show_chain(goals()[1].chain.placed(SoundPlace.MIRROR_TREE, r"E:\Car"), None, "")
    check_songs(qtbot, page, service)
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.outcome.isVisible())
    page.group_chips.set_value("written")
    settle(qtbot, page)
    page.table.selectRow(0)
    shown = " ".join(label.text() for label in page.why_pane.findChildren(QLabel))
    assert " ".join(said) in shown


def test_the_question_before_a_trim_names_the_marks() -> None:
    item = {
        "path": r"M:\Music\Book.mp3",
        "length_before_seconds": 60.0,
        "length_after_seconds": 50.0,
        "removed": {"start_seconds": 0, "start_reason": "", "end_seconds": 0, "end_reason": ""},
        "plan": {
            "tag_changes": [
                {"name": "Chapter marks", "action": "moved", "reason": "They move with the music."}
            ],
            "notes": _SAID[:1],
        },
    }
    row = change_rows(item, {})[-1]
    assert (row.field, row.after) == ("Chapter marks", f"Move with the music. {_SAID[0]}")
