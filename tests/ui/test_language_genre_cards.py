"""Draft labels keep artists, family names, stable choices and read-only status data intact."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.genres_extras import OwnedPlayedView, read_all_again_text
from beatneat.ui.genres_fingerprints import FingerprintsFigure, FingerprintsView, FingerprintView
from beatneat.ui.genres_release_strip import ReleaseTotals
from beatneat.ui.genres_rows import RowButton, RowFacts


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_fingerprints_keep_the_music_and_choices_in_a_draft(qtbot: Any, lang: str) -> None:
    artist = FingerprintView(
        "id",
        "Artist {n} & Co",
        2,
        (("rock", "Family {n}", 1.0),),
        genres=(("Style {n}", 1.0),),
        song="Song <one>",
    )
    figure = FingerprintsFigure((artist,), family_labels={"rock": "Family {n}"})
    english = artist.coverage()
    with using_catalog(load_catalog(lang)):
        board = FingerprintsView()
        qtbot.addWidget(board)
        font = board.font()
        font.setPointSize(17)
        board.setFont(font)
        board.resize(540, 820)
        board.show()
        board.set_figure(figure)
        qtbot.waitUntil(lambda: bool(board.chart._targets))
        assert board.search.accessibleName() != "Find an artist, album or song"
        assert board.search.headings["artists"].text() != "Artists"
        assert board.search.lists["artists"].objectName() == "genresMusicArtists"
        assert board.sort.value() == "tracks"
        assert board.sort.button("similarity").text() != "Most like the selected"
        how = board.how_text.text().replace("\u00a0", " ")  # French keeps "100 %" on one line
        assert board.how_text.wordWrap() and "100 %" in how
        assert "Each family" not in board.how_text.text()
        assert board.key_wheel.accessibleName() != "Key to the fingerprints"
        assert artist.coverage() != english
        tip = board.chart.tooltip_html(0)
        assert "Artist {n} &amp; Co" in tip and "Family {n}" in tip and "Style {n}" in tip
        assert "Song &lt;one&gt;" in tip and "Marked:" not in tip
        assert board.chart._third_line(artist) != "Marked: Song <one>"
        assert board.chart._third_line(artist).endswith(artist.song)
        assert not board.grab().isNull()
        row = RowButton()
        qtbot.addWidget(row)
        row.set_facts(RowFacts(artist.name, "", "", artist.name, selected=True))
        assert row.accessibleDescription() not in {"", "Selected"}
        assert row.toolTip() == artist.name
    assert artist.coverage() == english


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_owned_and_played_keep_account_and_release_keys(
    qtbot: Any, lang: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    with using_catalog(load_catalog(lang)):
        view = OwnedPlayedView()
        qtbot.addWidget(view)
        view._accounts({"accounts": [{"name": "Everyone"}], "default_account": "Everyone"})
        assert view.account_box.currentData() == "Everyone"
        assert view.account_box.itemText(0) != "Everyone"
        assert view.account_box.itemData(0) == ""
        assert view.account_box.itemText(1) == "Everyone"
        assert view.period_box.value() == "all_time"
        assert view.period_box.button("last_12_months").text() != "Last 12 months"
        assert view.read_button.accessibleName() != "Read plays from Plex now"
        assert view.read_button.toolTip() and "every track" not in view.read_button.toolTip()
        calls: list[tuple[str, str]] = []
        monkeypatch.setattr(view, "_control_read", lambda key, text: calls.append((key, text)))
        view.pause_read_all_again()
        view.continue_read_all_again()
        assert [key for key, _ in calls] == ["pause", "continue_read"]
        assert all("Read all plays again" not in text for _, text in calls)
        view.set_release_mode("owned")
        assert view.strip.mode() == "owned" and view.strip.title == view.release_title.text()
        assert "When the music" not in view.strip.title
        assert view.strip.empty_text() != "No songs to place by release year."
        lines = ReleaseTotals(5, 2, 11.5, ("Artist {n}",)).lines()
        assert "Artist {n}" in lines[-1] and "Most played" not in lines[-1]
        assert "Tracks owned" not in lines[0] and "5" in lines[0]


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_reread_reasons_are_data_and_known_states_are_translated(lang: str) -> None:
    day = date(2026, 5, 4)
    status = {
        "schedule": "monthly",
        "next_night": day.isoformat(),
        "last": {"result": "kept", "message": "Server {n} rejected."},
    }
    english = read_all_again_text(status, today=day)
    assert (
        english
        == "Full re-read kept the plays already read: Server {n} rejected. Next: early today."
    )
    with using_catalog(load_catalog(lang)):
        words = read_all_again_text(status, today=day)
        assert "Server {n} rejected." in words and "Full re-read" not in words
        assert "today" not in words
        kept = {"result": "kept", "message": "Server…...", "ago": "12 min ago"}
        result = read_all_again_text({"schedule": "manual", "last": kept})
        assert "Server…..." in result and "12 min ago" not in result
        assert (
            read_all_again_text({"schedule": "manual"})
            != "No full re-read yet. Only when you choose it."
        )
        assert (
            read_all_again_text({"paused": True})
            != "Full re-read paused. Continue starts from the beginning."
        )
    assert read_all_again_text(status, today=day) == english
