"""Fingerprint look-alikes says everything through the message catalogue. File names stay as they
are, and the question names the places the copies really go to."""

from pathlib import Path

import pytest
from PySide6.QtWidgets import QAbstractButton, QLabel
from pytestqt.qtbot import QtBot
from tests.ui.look_alikes_pages import check_look_alikes, mark_others, seed_look_alikes

from beatneat.application.look_alikes import ChosenFile, ChosenGroup
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.look_alikes_question import removal_question
from beatneat.ui.main_window import MainWindow


def _raw(text: str, data: tuple[str, ...]) -> bool:
    """English words that didn't come from the catalogue (pseudo words carry accents)."""

    # The window adds the last words to a control without a tooltip of its own.
    for part in (*data, "Press F1 for help."):
        text = text.replace(part, "")
    return any(
        len(word) > 2 and word.isascii() and word.isalpha() and not word.isupper()
        for word in text.replace("\n", " ").split()
    )


def test_every_word_of_the_page_comes_from_the_catalogue(qtbot: QtBot, tmp_path: Path) -> None:
    engine = create_database(tmp_path / "words.db")
    factory = create_session_factory(engine)
    folder = tmp_path / "Music"
    seed_look_alikes(
        factory,
        [[folder / "Aa" / "Low Tide.flac", folder / "Bb" / "Low Tide.mp3"]],
        lengths=[[180.0, 260.0]],
    )
    with using_catalog(load_catalog("pseudo")):
        window = MainWindow(factory)
        qtbot.addWidget(window)
        try:
            page = check_look_alikes(window)
            mark_others(page)
            page.open_group(page.model.groups()[0].key)
            data = ("Low Tide", "FLAC", "MP3", ".flac", ".mp3", str(folder), "Aa", "Bb")
            shown = [
                (part.objectName(), text)
                for kind in (QLabel, QAbstractButton)
                for part in page.findChildren(kind)
                for text in (part.text(), part.toolTip(), part.accessibleName())
                if text and "<" not in text
            ]
            assert len(shown) > 40
            assert [each for each in shown if _raw(each[1], data)] == []
        finally:
            window.close()
            engine.dispose()


@pytest.mark.parametrize("language", ["en", "de", "fr", "es", "pseudo"])
def test_the_question_names_each_copy_its_kept_copy_and_where_it_goes(
    tmp_path: Path, language: str
) -> None:
    paths = (tmp_path / "A {n}" / "GOES {n}.mp3", tmp_path / "B" / "ALSO.mp3")
    kept = tmp_path / "Main" / "STAYS & 98.mp3"
    group = ChosenGroup(
        "a" * 64,
        180_000,
        (ChosenFile(kept, 1, 1),),
        tuple(ChosenFile(path, 1, 1) for path in paths),
    )
    preview = {
        "groups": [
            {
                "refusal_detail": {"chosen": group.key},
                "remove_paths": [str(path) for path in paths],
                "members": [{"path": str(kept), "kept": True, "integrity": "damaged"}],
            }
        ],
        "removal_destinations": {
            str(paths[0]): "windows_recycle_bin",
            str(paths[1]): "managed_recovery",
        },
    }
    with using_catalog(load_catalog(language)):
        spec = removal_question(preview, [group], UserSettings())
    first, second = spec.rows
    assert (first.track, second.track) == ("GOES {n}.mp3", "ALSO.mp3")
    assert (first.before, second.before) == tuple(str(path.parent) for path in paths)
    assert first.after != second.after
    assert all("STAYS & 98.mp3" in row.field for row in spec.rows)
    # A copy in the Recycle Bin has no Undo here, and the question says so in view.
    assert spec.no_undo and spec.kind == "remove"
    # A damaged copy that stays is named before everything else.
    assert "STAYS & 98.mp3" in spec.problems[0]


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
def test_byte_results_distinguish_matches_from_candidates(
    qtbot: QtBot, tmp_path: Path, language: str
) -> None:
    from dataclasses import replace

    from beatneat.application.exact_duplicate_service import (
        ExactDuplicateAnalysis,
        ExactDuplicateGroup,
    )

    engine = create_database(tmp_path / "evidence.db")
    factory = create_session_factory(engine)
    paths = [tmp_path / "Music" / name for name in ("A.mp3", "B.mp3", "C.mp3")]
    seed_look_alikes(factory, [paths])
    with using_catalog(load_catalog(language)):
        window = MainWindow(factory)
        qtbot.addWidget(window)
        try:
            page = check_look_alikes(window)
            key = page.model.listed()[0]
            page.open_group(key)
            controller = window.look_alikes_controller
            result = ExactDuplicateAnalysis(
                key.partition(":")[0],
                3,
                2,
                (),
                (paths[2],),
                (),
                False,
                hashed_paths=tuple(paths[:2]),
                duration_ms=180_000,
            )
            controller._on_exact_duplicate_finished(result)
            nothing = page.group.bytes_label.text()
            words = {card.path: card.bytes.text() for card in page.group.cards}
            assert nothing and words[paths[0]] == words[paths[1]] != words[paths[2]]
            group = ExactDuplicateGroup("1" * 64, 1000, (paths[0], paths[1]))
            controller._on_exact_duplicate_finished(replace(result, exact_groups=(group,)))
            assert page.group.bytes_label.text() not in {"", nothing}
            words = {card.path: card.bytes.text() for card in page.group.cards}
            assert "1" * 12 in words[paths[0]] and "1" * 12 not in words[paths[2]]
            assert not result.source_removal_authorized
            assert page.marked_copies() == ()
            controller._on_exact_duplicate_finished(replace(result, cancelled=True))
            assert page.group.bytes_label.text() not in {"", nothing}
            assert all(card.bytes.isHidden() for card in page.group.cards)
        finally:
            window.close()
            engine.dispose()
