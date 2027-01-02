"""Offscreen, made-up songs only."""

import re
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from PySide6.QtCore import Qt
from tests.unit.application.test_why_split import library

from beatneat.application.why_split import explain
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.player_albums import PLAYERS, PLEX_LOCAL
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.why_split import WhySplitDialog, _players, report_html


def _result(tmp_path: Path, songs: list[dict[str, Any]]) -> dict[str, Any]:
    factory = create_session_factory(create_database(tmp_path / "songs.sqlite3"))
    library(factory, tmp_path / "m", songs)
    return explain(factory, "Glass Park")


def _plain(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>|&nbsp;", " ", html))


@pytest.mark.parametrize(
    ("now", "before", "drafted"),
    [
        ((), (), True),
        (("Other",), ("Other",), True),
        (None, None, True),
        (("Changed elsewhere",), (), False),
        ((), ("Other",), False),
        (("Other",), None, False),
    ],
)
def test_editor_drafts_only_what_is_still_as_it_was(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: Any,
    now: tuple[str, ...] | None,
    before: tuple[str, ...] | None,
    drafted: bool,
) -> None:
    from unittest.mock import Mock

    from PySide6.QtWidgets import QMessageBox

    from beatneat.ui.tag_editor_dialog import TagEditorDialog

    monkeypatch.setattr(
        "beatneat.ui.tag_editor_dialog.show_notice", lambda *args: QMessageBox.StandardButton.Yes
    )
    for field in ("album_artist", "album"):
        editor = TagEditorDialog(
            ((2, tmp_path / "sample.mp3"),),
            Mock,
            read_form=lambda progress, cancel, field=field: {field: now},
            suggestion=(field, before, "Cloud Loom"),
        )
        qtbot.addWidget(editor)
        qtbot.waitUntil(lambda editor=editor: not editor._runner.busy, timeout=8000)
        expected = [{"action": "set", "field": field, "value": "Cloud Loom"}] if drafted else []
        assert editor.form.tag_actions() == expected
        if expected:
            editor.form.resets[field].click()
        editor.reject()


def test_the_reason_the_songs_and_the_way_in_this_order(tmp_path: Path) -> None:
    result = _result(tmp_path, [{}, {}, {}, {"folder": "Extra", "owner": "Loom & Friends"}])
    text = _plain(report_html(result, True))
    order = [
        "Plex with its usual settings shows this album 2 times, because this song is in another "
        "folder and names another album artist.",
        "Navidrome, and Kodi show this album 2 times, because this song names another album "
        "artist.",
        "Jellyfin shows this album 2 times, because this song is in another folder.",
        "4. Song 4",
        "Loom & Friends".replace("&", "&amp;"),
        "For one album in Plex with its usual settings and Jellyfin : the same folder".replace(
            " :", ":"
        ),
        "For one album in Plex, Navidrome, and Kodi: the same album artist",
        "04.mp3",
    ]
    places = [text.find(part) for part in order]
    assert -1 not in places and places == sorted(places), text
    # What splits nowhere is no finding, and the page names no manual.
    assert "no player splits" not in text


def test_nothing_explains_it(tmp_path: Path) -> None:
    result = _result(tmp_path, [{}, {}, {"owner": None}])
    text = _plain(report_html(result, True))
    assert "No tested player splits these songs for their tags or folders." in text
    assert "Different, but no player splits for it Album artist Cloud Loom" in text
    assert "Suggestion" not in text


@pytest.mark.parametrize("missing", [True, False])
def test_no_all_clear_for_an_incomplete_comparison(tmp_path: Path, missing: bool) -> None:
    factory = create_session_factory(create_database(tmp_path / "songs.sqlite3"))
    files = library(factory, tmp_path, [{}, {"owner": None}, {"album": "New"}], album="Glass Park")
    if missing:
        files[-1].unlink()
    result = explain(factory, "Glass Park")
    assert result["saved"] if missing else result["changed"]
    text = _plain(report_html(result, True))
    assert "No tested player" not in text and "no player splits" not in text
    assert "Album artist" in text and "03.mp3" in text


def test_one_literal_credit_is_not_two_separate_names(tmp_path: Path) -> None:
    result = _result(tmp_path, [{"owner": "Leaf · Rain"}, {"owner": ["Leaf", "Rain"]}])
    assert result["splits"]
    text = _plain(report_html(result, False))
    assert "Leaf · Rain" in text and "Navidrome" in text
    owners = next(item for item in result["differences"] if item["field"] == "album_artist")
    assert len({group["value"] for group in owners["groups"]}) == 2


def test_another_title_in_the_same_file_prevents_an_all_clear(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "songs.sqlite3"))
    library(factory, tmp_path, [{}, {"album": ["Glass Park", "Other Release"]}], album="Glass Park")
    result = explain(factory, "Glass Park")
    text = _plain(report_html(result, True))
    assert "No tested player" not in text and "02.mp3" in text
    assert "more than one value" in text


def test_editions_stay_as_they_are(tmp_path: Path) -> None:
    result = _result(tmp_path, [{}, {}, {"album": "Glass Park (Live)"}])
    text = _plain(report_html(result, True))
    assert "Keep them as they are" in text and "For one album" not in text


def test_plex_is_named_by_its_settings_only_where_they_matter() -> None:
    assert _players(["Plex", PLEX_LOCAL, "Kodi"]) == "Plex and Kodi"
    assert _players(["Plex", "Jellyfin"]) == "Plex with its usual settings and Jellyfin"
    assert _players([PLEX_LOCAL]) == "Plex with “Prefer local metadata”"


def test_local_plex_and_one_other_player_take_a_plural_verb(tmp_path: Path) -> None:
    result = _result(tmp_path, [{}, {"owner": "Other"}])
    shown = result["splits"][0]["shown"][0]
    shown["players"] = [PLEX_LOCAL, "Navidrome"]
    text = _plain(report_html(result, True))
    assert "and Navidrome show this album" in text


@pytest.mark.parametrize("language", ["en", "de", "fr", "es", "pseudo"])
def test_every_album_of_the_table_has_a_sentence_in_every_language(language: str) -> None:
    """Every reason, every way and every note of the 195 measured albums."""

    from tests.unit.domain.test_player_albums import _ALBUMS, _songs

    from beatneat.application.why_split import _blocks, _differences
    from beatneat.audio.album_tags import AlbumTags
    from beatneat.domain.player_albums import splits

    with using_catalog(load_catalog(language)):
        for name in _ALBUMS:
            songs = _songs(name)
            found = splits(songs)
            reasons = {why for split in found for apart in split.apart for why in apart.reasons}
            folders = {song.key: song.folder for song in songs}
            tags = {song.key: AlbumTags() for song in songs}
            html = report_html(
                {
                    "limited": False,
                    "songs": [
                        {
                            "id": song.key,
                            "title": song.title,
                            "file": song.file,
                            "track": song.number,
                        }
                        for song in songs
                    ],
                    "splits": _blocks(found, songs),
                    "differences": _differences(songs, tags, [], folders, reasons),
                    "saved": [],
                    "away": [],
                    "changed": [],
                    "hidden": False,
                    "suggestion": None,
                    "plex": [],
                },
                True,
            )
            assert "{" not in html
            if language == "en" and found:
                sentences = re.findall(r"shows? this album \d times, because [^.]+\.", html)
                assert len(sentences) == sum(len(split.apart) for split in found)
                assert "  " not in "".join(sentences) and ", ." not in "".join(sentences)


def test_escape_clears_the_title_before_closing_the_dialog(qtbot: Any) -> None:
    dialog = WhySplitDialog("", lambda *args, **kwargs: pytest.fail("Unexpected search"), False)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.search.setText("Glass Park")
    assert dialog.check.isEnabled()
    qtbot.keyClick(dialog.search, Qt.Key.Key_Escape)
    assert dialog.isVisible() and not dialog.search.text()
    assert not dialog.check.isEnabled()
    qtbot.keyClick(dialog.search, Qt.Key.Key_Escape)
    assert not dialog.isVisible()


def test_compare_then_open_only_the_named_songs(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "songs.sqlite3"))
    files = library(factory, tmp_path / "m", [{}, {"owner": "Other"}, {}])

    def compare(title: str, **kwargs: Any) -> dict[str, Any]:
        return explain(factory, title, **kwargs)

    dialog = WhySplitDialog("Glass Park", compare, True)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog.preview.isEnabled, timeout=8000)
    text = dialog.report.toPlainText()
    assert "Suggestion: album artist “Cloud Loom” for this song." in text
    assert dialog.preview.toolTip() and dialog.search.toolTip()
    assert not dialog.bar.isVisible() and not dialog.status.isVisible()
    dialog.search.setText("Other")
    assert not dialog.preview.isEnabled()
    dialog.search.setText("Glass Park")
    dialog.check.click()
    qtbot.waitUntil(dialog.preview.isEnabled, timeout=8000)
    dialog.preview.click()
    assert dialog.selection == (((2, files[1]),), ("album_artist", ("Other",), "Cloud Loom"))
    reader = WhySplitDialog("Glass Park", compare, False)
    qtbot.addWidget(reader)
    reader.show()
    qtbot.waitUntil(lambda: "Suggestion" in reader.report.toPlainText(), timeout=8000)
    assert not reader.preview.isEnabled()


def test_a_click_while_it_reads_says_so_and_cancel_ends_it(qtbot: Any) -> None:
    seen: list[Event] = []

    def compare(title: str, *, progress: Any, cancel: Event) -> dict[str, Any]:
        seen.append(cancel)
        progress(300, 300, "titles")
        progress(3, 12, "songs")
        if not cancel.wait(20):
            pytest.fail("Cancel did not arrive")
        raise InterruptedError

    dialog = WhySplitDialog("Glass Park", compare, True)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: "3 of 12" in dialog.status.text(), timeout=8000)
    assert "Reading the songs… 3 of 12 songs done · 25%" in dialog.status.text()
    assert dialog.bar.isVisible() and (dialog.bar.value(), dialog.bar.maximum()) == (3, 12)
    dialog._start()
    assert "Wait, or choose Cancel." in dialog.status.text()
    assert dialog.dismiss.text() == "Cancel"
    dialog.dismiss.click()
    assert seen[0].is_set() and not dialog.isVisible()


def test_large_library_keeps_processing_events(qtbot: Any, tmp_path: Path) -> None:
    """Measure the actual title search with 300,000 synthetic rows and no music files."""
    from itertools import pairwise
    from time import perf_counter

    from PySide6.QtCore import QTimer
    from sqlalchemy import text

    engine = create_database(tmp_path / "large.sqlite3")
    factory = create_session_factory(engine)
    with engine.begin() as connection:
        connection.execute(
            text("""
            WITH RECURSIVE songs(i) AS (
                SELECT 1 UNION ALL SELECT i + 1 FROM songs WHERE i < 300000
            )
            INSERT INTO inventory_records (
                path, normalized_path, filename, size_bytes, modified_time_ns,
                status, discovered_at, artwork_count, metadata_state, fingerprint_state,
                provider_lookup_state, identification_state, recording_confidence_band,
                release_confidence_band, review_state, candidate_count, album
            ) SELECT 'song' || i || '.mp3', 'song' || i || '.mp3', 'song' || i || '.mp3',
                1000, i, 'ok', '2026-01-01 00:00:00.000000', 0, 'read', 'not_started',
                'not_started', 'not_started', 'unmatched', 'unmatched', 'not_ready', 0,
                'Sky ' || (i / 10) FROM songs
        """)
        )

    def compare(title: str, **kwargs: Any) -> dict[str, Any]:
        return explain(factory, title, **kwargs)

    dialog = WhySplitDialog("", compare, False)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.search.setText("Sky 29999")
    ticks = [perf_counter()]
    timer = QTimer(dialog)
    timer.timeout.connect(lambda: ticks.append(perf_counter()))
    timer.start(15)
    dialog.check.click()
    qtbot.waitUntil(lambda: not dialog._runner.busy, timeout=60000)
    timer.stop()
    ticks.append(perf_counter())
    assert "song299999.mp3" in dialog.report.toPlainText()
    assert max(b - a for a, b in pairwise(ticks)) < 0.25
    engine.dispose()


def test_every_player_of_the_rules_is_in_the_table() -> None:
    from tests.unit.domain.test_player_albums import _TABLE

    assert all(set(album["shown"]) == set(PLAYERS) for album in _TABLE["albums"])
    assert set(_TABLE["tested"]) == set(PLAYERS) - {PLEX_LOCAL}
