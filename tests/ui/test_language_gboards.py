"""Display-only draft messages on names, fingerprints and artist comparison charts."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from PySide6.QtCore import QPointF

from beatneat.domain.genre_fingerprints import likeness_note
from beatneat.messages import display_number, load_catalog, using_catalog
from beatneat.ui.genres_band_evolution import BandChart, BandEvolutionView, prepare_band
from beatneat.ui.genres_fingerprints import FingerprintsFigure, FingerprintsView, FingerprintView
from beatneat.ui.genres_names_board import NamesBoard
from beatneat.ui.genres_time_models import (
    LANE_DIMENSIONS,
    PLACEMENTS,
    ArtistChoice,
    BandAlbum,
    BandEvolution,
    BandLaneInfo,
    BandSong,
    LooseName,
    NameFamily,
    NamesFigure,
    short_name,
)
from beatneat.ui.messages_pages import CLEAR_SEARCH


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_names_show_the_map_and_keep_the_supplied_family_and_genre(qtbot: Any, lang: str) -> None:
    whole = "Genre <one> & " + "music " * 14
    data = NamesFigure(
        (7, 3, 1, 1),
        (12345, 300, 15, 1),
        (NameFamily("key", "Family {n} & Co", 2, 11, 12660),),
        (LooseName(short_name(whole), 1, "Other", drill={"label": whole}, key=whole),),
    )
    with using_catalog(load_catalog(lang)):
        board = NamesBoard()
        qtbot.addWidget(board)
        font = board.font()
        font.setPointSize(17)
        board.setFont(font)
        board.resize(460, 840)
        board.set_figure(data)
        board.show()
        qtbot.waitExposed(board)
        assert not board.grab().isNull()
        assert board.accessibleName() != "Names to families"
        description = board.accessibleDescription()
        assert "genre names on" not in description
        assert "Family {n} & Co" in description and display_number(12345) in description
        assert "Family {n} &amp; Co" in board.tooltip_html(0)
        assert "names in your tags" not in board.tooltip_html(0)
        tip = board.tooltip_html(1)
        assert "Not in the family map" not in tip and "Other" in tip
        assert "Genre &lt;one&gt; &amp; " + "music " * 14 in tip
        assert board._caption_tooltip(board._headline.center())
        assert display_number(12345) in board._caption_tooltip(board._bars[1][1][0][1].center())
        for (_key, source), (label, _colour, _line) in zip(
            PLACEMENTS, board.placement_entries(), strict=True
        ):
            assert source != label and label in description
        model = board.table_model()
        assert model.rows[0][1] != ("Family", "family")
        assert "Not in the map" not in model.rows[1][1][0]
        assert model.rows[1][1][1] == "zz" and "Other" in model.rows[1][1][0]
        assert model.picks[1][0].key == ("name", whole)
        assert model.picks[1][0].drill == {"label": whole}
    exported = board.table_model()
    assert exported.headings == ("Name", "What it is", "Styles", "Names", "Tracks")
    assert exported.rows[0][1] == ("Family", "family")
    assert exported.rows[1][1][0] == "Not in the map (counts in Other)"
    assert exported.picks == model.picks


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_comparison_has_readable_search_prompts_and_stable_group_keys(
    qtbot: Any, lang: str
) -> None:
    with using_catalog(load_catalog(lang)):
        view = BandEvolutionView()
        qtbot.addWidget(view)
        font = view.font()
        font.setPointSize(17)
        view.setFont(font)
        view.resize(720, 840)
        view.show()
        qtbot.waitExposed(view)
        assert view.compare.placeholderText() != "Compare with another artist"
        assert view.search.placeholderText() != "Find an artist"
        for box in view.search, view.compare:
            assert box.accessibleName() == box.placeholderText()
            assert box.toolTip() == f"{box.placeholderText()} {CLEAR_SEARCH()}"
        assert view.grouping.accessibleName() != "Group songs by"
        choices: list[str] = []
        view.grouping_changed.connect(choices.append)
        for i, (key, _) in enumerate(LANE_DIMENSIONS):
            assert view.grouping.itemData(i) == key
            view.grouping.setCurrentIndex(i)
        assert choices == [key for key, _ in LANE_DIMENSIONS[1:]]
        assert view.grouping.currentText() != "Key"
        artist = ArtistChoice("id", "Other")
        view.set_artists([artist])
        wanted: list[tuple[int, str]] = []
        view.artist_wanted.connect(lambda slot, key: wanted.append((slot, key)))
        view.choose(1, artist.name)
        assert view.clear_compare.text() != "Show one"
        assert view.clear_compare.toolTip() != "Show only the first artist."
        view.charts[1].set_figure(None)
        assert view.charts[1].accessibleName() != view.charts[0].title
        assert "Choose an artist" not in view.charts[1].accessibleDescription()
        view.clear_compare.click()
        assert wanted == [(1, "id"), (1, "")]


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_band_keeps_drills_and_genre_labels_but_speaks_the_draft(qtbot: Any, lang: str) -> None:
    song = BandSong(
        42,
        "Song <one>",
        "a",
        1990,
        genre="Tracks",
        mood="Calm",
        bpm=65,
        key="A minor",
        drill={"facet": {"value": "42"}},
    )
    data = BandEvolution(
        ArtistChoice("key", "Artist {n}" * 6),
        (BandAlbum("a", "Album & Co", 1990, 12345), BandAlbum("b", "Later", 2001, 1)),
        (song, replace(song, track_id=43, album_key="b", year=2001, genre="Other", bpm=155)),
    )
    figure = prepare_band(data, "tempo")
    with using_catalog(load_catalog(lang)):
        board = BandChart()
        qtbot.addWidget(board)
        font = board.font()
        font.setPointSize(17)
        board.setFont(font)
        board.resize(360, 800)
        board.set_figure(figure)
        board.show()
        qtbot.waitExposed(board)
        assert not board.grab().isNull()
        assert board.accessibleName() != "Band evolution"
        assert "mostly" not in board.accessibleDescription() and "Tracks" in board.describe()
        assert data.artist.name in board._caption_tooltip(QPointF(8, 8))
        assert board.table_model().rows[0][-1][0] == display_number(12345)
        assert "Album &amp; Co" in board.tooltip_html(0)
        targets = board.targets()
        by_kind = {
            target.pick.kind: i for i, target in reversed(list(enumerate(targets))) if target.pick
        }
        ribbon = targets[by_kind["albumgenre"]].pick
        assert ribbon.label == ribbon.drill["label"] == "Tracks on Album & Co"
        assert "Tracks" in ribbon.display_label and " on " not in ribbon.display_label
        ribbon_tip = board.tooltip_html(by_kind["albumgenre"])
        assert "Next album" not in ribbon_tip and "Later" in ribbon_tip
        assert "Album &amp; Co (1990)" in ribbon_tip
        song_tip = board.tooltip_html(by_kind["song"])
        assert "Song &lt;one&gt;" in song_tip and "A minor" not in song_tip
        lane = targets[by_kind["lane"]].pick
        assert lane.key == ("lane", "key", "tempo", "Under 80 BPM")
        assert lane.label.startswith("Under 80 BPM") and lane.label == lane.drill["label"]
        assert lane.display_label and "Under 80" not in lane.display_label
        assert "Under 80" not in board.tooltip_html(by_kind["lane"])
        real = replace(
            data,
            grouping="tempo",
            lanes=(BandLaneInfo("slow", "Slow (under 90 BPM)"),),
            songs=(replace(song, group="slow"),),
        )
        board.set_figure(prepare_band(real, "tempo"))
        placed = next(t.pick for t in board.targets() if t.pick and t.pick.kind == "lane")
        assert placed.key[-1] == "slow"
        assert "90" in placed.display_label and "under" not in placed.display_label
    assert board.table_model().rows[0][-1][0] == "12,345"


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_fingerprint_hint_explanation_and_album_cell_use_the_draft(qtbot: Any, lang: str) -> None:
    album = FingerprintView("id", "Album {n}", 12345, (), kind="album", by="Artist")
    figure = FingerprintsFigure((), pinned=(album,), family_labels={"rock": "Rock & More"})
    with using_catalog(load_catalog(lang)):
        view = FingerprintsView()
        qtbot.addWidget(view)
        view.set_figure(figure)
        assert view.search.toolTip() == f"{view.search.placeholderText()} {CLEAR_SEARCH()}"
        assert view.explanation.text() != likeness_note(len(figure.spokes))
        assert "Rock & More" in view.key_wheel.accessibleDescription()
        row = view.chart.table_model().rows[0]
        assert row[0][0].startswith(album.name) and row[0][1] == "album {n} (album)"
        assert row[1] == (display_number(12345), 12345.0)
        if lang == "es":
            assert "álbum" in row[0][0].lower()
        view.set_figure(replace(figure, spokes=figure.spokes[:2]))
        assert view.explanation.text() != likeness_note(2) and "2" in view.explanation.text()
    assert view.chart.table_model().rows[0][0][0] == "Album {n} (album)"


def test_compared_artists_never_show_a_fragment_of_a_year(qtbot: Any) -> None:
    """Adjacent years in comparison mode can leave only a few pixels between covers."""
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QFontMetricsF, QImage, QPainter

    from beatneat.ui.genres_time_style import tokens_of

    dates: list[tuple[str, float, float]] = []

    class Capture(QPainter):
        def drawText(self, rect: QRectF, flags: int, text: str) -> None:
            if text.isdecimal() and len(text) == 4:
                dates.append(
                    (text, QFontMetricsF(self.font()).horizontalAdvance(text), rect.width())
                )

    with using_catalog(load_catalog("de")):
        chart = BandChart()
        qtbot.addWidget(chart)
        font = chart.font()
        font.setPointSize(17)
        chart.setFont(font)
        chart.resize(285, 1200)
        data = BandEvolution(
            ArtistChoice("id", "Group"),
            tuple(BandAlbum(str(i), f"Record {i}", 1990 + i, 1) for i in range(12)),
            tuple(BandSong(i, "Song", str(i), 1990 + i, genre="Jazz") for i in range(12)),
        )
        chart.set_figure(prepare_band(data, "genre", years=(1990, 2012)))
        image = QImage(chart.size(), QImage.Format.Format_ARGB32_Premultiplied)
        painter = Capture(image)
        try:
            chart._paint(painter, tokens_of(chart))
        finally:
            painter.end()
        assert dates
        assert all(needed <= available for _, needed, available in dates), dates
        for index, album in enumerate(data.albums):
            assert album.title in chart.tooltip_html(index)
            assert str(album.year) in chart.tooltip_html(index)


@pytest.mark.parametrize(
    ("dimension", "key", "label"),
    [
        ("genre", "unknown", "Unknown"),
        ("style", "unknown", "Unknown"),
        ("key", "8", "8"),
    ],
)
def test_group_names_do_not_become_a_different_lane(
    qtbot: Any, dimension: str, key: str, label: str
) -> None:
    with using_catalog(load_catalog("de")):
        chart = BandChart()
        qtbot.addWidget(chart)
        song = BandSong(1, "Song", "a", 1990, genre="Unknown", group=key)
        data = BandEvolution(
            ArtistChoice("id", "Group"),
            (BandAlbum("a", "First", 1990, 1),),
            (song,),
            grouping=dimension,
            lanes=(BandLaneInfo(key, label),),
        )
        chart.set_figure(prepare_band(data, dimension))
        lane = next(t.pick for t in chart.targets() if t.pick and t.pick.kind == "lane")
        assert (lane.display_label or lane.label) == f"{label} · Group"
        assert lane.key[-1] == key
