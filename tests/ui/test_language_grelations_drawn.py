"""Relationship map rendering in a draft cannot change identities or drill data."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QEvent, QPoint
from PySide6.QtGui import QHelpEvent, QImage, QPainter
from PySide6.QtWidgets import QPushButton, QToolTip
from pytestqt.qtbot import QtBot
from tests.genre_relations_fixtures import genre_graph, sankey_data

from beatneat.messages import display_number, load_catalog, using_catalog
from beatneat.ui.genre_relations import panels
from beatneat.ui.genre_relations.models import counted


@pytest.mark.parametrize(
    ("language", "track", "tracks", "artists", "selected"),
    [
        ("en", "track", "tracks", "Top artists", "Selected"),
        ("de", "Titel", "Titel", "Wichtigste Interpreten", "Ausgewählt"),
        ("fr", "morceau", "morceaux", "Artistes principaux", "Sélection"),
        ("es", "pista", "pistas", "Artistas principales", "Selección"),
    ],
)
def test_map_tooltip_speaks_counts_but_preserves_genre_and_artist_data(
    qtbot: QtBot, language: str, track: str, tracks: str, artists: str, selected: str
) -> None:
    data = genre_graph(families=2, version="trial-map-escaping")
    first = replace(data.subgenres[0], top_artists=("Tree & Family <Duo>",))
    data = replace(data, subgenres=(first, *data.subgenres[1:]))
    with using_catalog(load_catalog(language)):
        assert counted(1, "tracks") == "1 " + track
        assert counted(12345, "tracks") == display_number(12345) + " " + tracks
        panel = panels.NetworkPanel()
        qtbot.addWidget(panel)
        view = panel.network
        panel.set_data(data)
        panel.show()
        try:
            qtbot.waitUntil(lambda: view.plan() is not None and not view.layout_busy())
            assert view.select_key("node|Classic Rock")
            choice = view.selection()
            assert choice and choice.label == "Classic Rock" and choice.query == first.query
            assert selected in view.accessibleDescription()
            assert "Classic Rock" in view.accessibleDescription()
            tip = view._tooltip_for(choice.key)
            assert "Tree &amp; Family &lt;Duo&gt;" in tip and artists in tip and tracks in tip
        finally:
            view.release_threads()
            panel.close()


def test_german_decades_fit_narrow_large_type_with_full_hover_and_stable_keys(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = sankey_data(version="trial-map-narrow", unit="album artists")
    tips: list[str] = []
    monkeypatch.setattr(QToolTip, "showText", lambda _point, text, *_: tips.append(text))
    with using_catalog(load_catalog("de")):
        panel = panels.SankeyPanel()
        qtbot.addWidget(panel)
        panel.set_framed(False)
        font = panel.font()
        font.setPointSizeF(18)
        panel.setFont(font)
        panel.resize(520, 780)
        panel.set_data(data)
        panel.show()
        view = panel.sankey
        try:
            qtbot.waitUntil(lambda: view.plan() is not None and not view.layout_busy())
            assert not panel.grab().isNull()
            assert view.width() <= 520
            geometry = view.geometry_now()
            assert geometry and len(geometry.headers) == len(data.decades)
            last = 0.0
            for index, (decade, center, total) in enumerate(geometry.headers):
                bounds = view._heading_bounds(geometry, index, view.fontMetrics().height())
                assert last < bounds.left() < center < bounds.right() <= view.width()
                last = bounds.right()
                point = QPoint(round(center), 9)
                view.event(QHelpEvent(QEvent.Type.ToolTip, point, view.mapToGlobal(point)))
                assert tips and decade[:4] + "er" in tips[-1]
                assert counted(total, data.unit) in tips[-1]
            plan = view.sankey_plan()
            assert plan and plan.flows
            for plural, noun in [(False, "Albuminterpret"), (True, "Albuminterpreten")]:
                flow = next(f for f in plan.flows if not f.stayed and (f.count > 1) == plural)
                assert view.select_key(flow.key)
                choice = view.selection()
                assert choice and choice.key == flow.key and choice.query == flow.query
                assert " to " in choice.label and " to " not in view.accessibleDescription()
                assert f"{flow.count} {noun} ·" in view._tooltip_for(flow.key)
                assert f"{flow.count} {noun} ·" in choice.details[0]
            assert "Jahrzehnte" in view.describe()
        finally:
            view.release_threads()
            panel.close()


def test_german_tree_fits_narrow_large_type_without_renaming_data(qtbot: QtBot) -> None:
    with using_catalog(load_catalog("de")):
        panel = panels.TreePanel()
        qtbot.addWidget(panel)
        panel.set_framed(False)
        font = panel.font()
        font.setPointSizeF(18)
        panel.setFont(font)
        panel.resize(480, 840)
        panel.set_data(genre_graph(families=2, version="trial-map-tree"))
        panel.show()
        view = panel.tree
        try:
            qtbot.waitUntil(lambda: view.plan() is not None and not view.layout_busy())
            assert "Bibliothek" in view._tooltip_for("root")
            assert "Classic Rock" in view._tooltip_for("sub|Rock|Classic Rock")
            assert "Interpreten" in view._tooltip_for("sub|Rock|Classic Rock")
            panel.radial_button.click()
            qtbot.waitUntil(lambda: view.mode() == "radial" and not view.layout_busy())
            assert not panel.grab().isNull()
            assert panel.width() <= 480
            buttons = [b for b in panel.findChildren(QPushButton) if b.isVisible()]
            for index, button in enumerate(buttons):
                assert button.width() >= button.fontMetrics().horizontalAdvance(button.text())
                assert panel.rect().contains(button.geometry())
                assert not any(
                    other.geometry().intersects(button.geometry()) for other in buttons[:index]
                )
        finally:
            view.release_threads()
            panel.close()


@pytest.mark.parametrize("language", ["fr", "es"])
def test_flow_compact_labels_keep_years_instead_of_repeating_the_decade_prefix(
    qtbot: QtBot, language: str
) -> None:
    from PySide6.QtGui import QFontMetricsF

    from beatneat.ui.genre_relations.style import caption_font, strong_font

    text: list[str] = []

    class Captions(QPainter):
        def drawText(self, *args: object) -> None:
            if isinstance(args[-1], str):
                text.append(args[-1])

    with using_catalog(load_catalog(language)):
        panel = panels.SankeyPanel()
        qtbot.addWidget(panel)
        panel.set_framed(False)
        panel.resize(610, 780)
        panel.set_data(sankey_data(version="trial-decades-prefix"))
        panel.show()
        view = panel.sankey
        try:
            qtbot.waitUntil(lambda: view.plan() is not None and not view.layout_busy())
            geometry = view.geometry_now()
            assert geometry is not None
            image = QImage(view.size(), QImage.Format.Format_RGB32)
            painter = Captions(image)
            try:
                view._paint(painter, "light")
            finally:
                painter.end()
            metrics = QFontMetricsF(strong_font(caption_font(view.font())))
            checked = 0
            for i, (decade, _, _total) in enumerate(geometry.headers):
                area = view._heading_bounds(geometry, i, metrics.height())
                if metrics.horizontalAdvance(decade[:4]) <= area.width():
                    assert decade[:4] in text[2 * i]
                    checked += 1
            assert checked >= 2
        finally:
            view.release_threads()
            panel.close()


@pytest.mark.parametrize("panel_type", [panels.TreePanel, panels.WheelPanel, panels.SankeyPanel])
def test_expanded_help_keeps_all_paragraphs_when_resizing(
    qtbot: QtBot, panel_type: type[panels.RelationPanel]
) -> None:
    with using_catalog(load_catalog("de")):
        panel = panel_type()
        qtbot.addWidget(panel)
        panel.set_framed(False)
        font = panel.font()
        font.setPointSizeF(16)
        panel.setFont(font)
        panel.resize(580, 510)
        panel.show()
        try:
            label = panel.help_label
            panel.help_button.click()
            qtbot.waitUntil(
                lambda: label.isVisible() and label.height() >= label.heightForWidth(label.width())
            )
            narrow = label.heightForWidth(label.width())
            assert label.height() >= narrow
            panel.resize(1200, 510)
            qtbot.waitUntil(lambda: label.heightForWidth(label.width()) <= label.height() < narrow)
            panel.help_button.click()
            assert not label.isVisible()
            panel.resize(580, 510)
            panel.help_button.click()
            qtbot.waitUntil(
                lambda: (
                    label.height() >= narrow
                    and label.height() >= label.heightForWidth(label.width())
                )
            )
        finally:
            panel.view.release_threads()
            panel.close()
