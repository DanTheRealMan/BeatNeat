"""A temporary page that hosts the four relationship views until the section's shell takes them.

``RelationsPage`` shows the panels one at a time (Decades, Wheel, Network, Tree), reads their
figures off the GUI thread through the data layer (``genre_history.reads``) and keeps a
selection bar: the selected mark in words and **Show N tracks**. Show N tracks turns the marks
into the Library drill-down with ``reads.selection`` (off the GUI thread too, for the exact
count) and emits ``drill_requested(drill, filters)``, the signal the Analytics workspace emits, so
the main window can open the Library the same way.

The Genres over time shell (another part) owns the section's tab and its shared controls; it
plugs the panels in directly (``panels.SankeyPanel`` and the rest) and may drop this page.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from beatneat.messages import current_catalog, using_catalog, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.genre_relations.models import GenreGraph, RelationSelection, SankeyData
from beatneat.ui.genre_relations.panels import (
    NetworkPanel,
    RelationPanel,
    SankeyPanel,
    TreePanel,
    WheelPanel,
)
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.thread_lifetime import DestructionGuard, release_threads_before_destruction

TABS: Final = (
    ("sankey", words.GRELATIONS_TAB_SANKEY),
    ("wheel", words.GRELATIONS_TAB_WHEEL),
    ("network", words.GRELATIONS_TAB_NETWORK),
    ("tree", words.GRELATIONS_TAB_TREE),
)
# The reads' sizes for these views: more than the defaults, folded by the views themselves.
TAXONOMY_GENRES: Final = 40
TAXONOMY_ARTISTS: Final = 6
GRAPH_NODES: Final = 160
GRAPH_EDGES: Final = 480


@dataclass(frozen=True, slots=True)
class RelationFigures:
    """Everything the four views draw, adapted from one read of the data layer."""

    artists: SankeyData | None = None
    albums: SankeyData | None = None
    graph: GenreGraph | None = None


# Default year: the original release.
DEFAULT_BASIS: Final = "original"


def read_figures(
    factory: Any, filters: Any = None, basis: str = DEFAULT_BASIS, span: Any = None
) -> RelationFigures:
    """Read and adapt the figures (call it off the GUI thread); ``basis`` is the year the
    decades count by (``original`` release, ``release`` or ``added``: the explorer's Year
    choice); ``span`` (0.8.64, a ``YearSpan`` by that year) keeps every figure to the tracks of
    those years. The three reads run in the genre worker process, as every Genre explorer view's
    do (``reads.in_worker``: their Python never takes turns with the window's)."""

    from beatneat.application.genre_history import reads
    from beatneat.application.genre_history.models import GraphLimits
    from beatneat.ui.genre_relations.adapters import relation_graph, sankey_from_flows

    if span is not None:
        basis = span.basis
    flows = reads.in_worker(
        "read_flows", factory, unit="artists", basis=basis, filters=filters, span=span
    )
    taxonomy = reads.in_worker(
        "read_taxonomy",
        factory,
        genres_per_family=TAXONOMY_GENRES,
        artists_per_genre=TAXONOMY_ARTISTS,
        filters=filters,
        span=span,
    )
    graph = reads.in_worker(
        "read_graph",
        factory,
        limits=GraphLimits(max_nodes=GRAPH_NODES, max_edges=GRAPH_EDGES, relations=True),
        filters=filters,
        span=span,
    )
    return RelationFigures(
        sankey_from_flows(flows, measure="members"),
        sankey_from_flows(flows, measure="albums"),
        relation_graph(taxonomy=taxonomy, graph=graph, families=graph.families or flows.families),
    )


class RelationsPage(QWidget):
    """See the module."""

    selection_changed = Signal(object)
    drill_requested = Signal(object, object)
    figures_ready = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("analyticsWorkspace")
        self._factory: Any = None
        self._filters: Any = None
        self._figures = RelationFigures()
        self._selection: RelationSelection | None = None
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._done)
        self._runner.failed.connect(self._failed)
        self._guard = DestructionGuard(self, self._release_threads)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        self.tabs = QTabBar()
        self.tabs.setObjectName("analyticsTabBar")
        self.tabs.setExpanding(False)
        for _name, label in TABS:
            self.tabs.addTab(label())
        layout.addWidget(self.tabs)
        self.status = QLabel("")
        self.status.setObjectName("analyticsStatus")
        self.status.setWordWrap(viewing_draft())
        self.status.hide()
        layout.addWidget(self.status)
        self.stack = QStackedWidget()
        self.panels: dict[str, RelationPanel] = {
            "sankey": SankeyPanel(),
            "wheel": WheelPanel(),
            "network": NetworkPanel(),
            "tree": TreePanel(),
        }
        for name, _label in TABS:
            panel = self.panels[name]
            self.stack.addWidget(panel)
            panel.selection_changed.connect(self._selected)
            panel.activated.connect(self._activated)
        layout.addWidget(self.stack, 1)
        self.selection_bar = QFrame()
        self.selection_bar.setObjectName("libraryAnalyticsFilter")
        bar = QHBoxLayout(self.selection_bar)
        bar.setContentsMargins(10, 6, 10, 6)
        selection_words = QVBoxLayout()
        selection_words.setSpacing(2)
        self.selection_label = QLabel("")
        self.selection_label.setWordWrap(viewing_draft())
        selection_words.addWidget(self.selection_label)
        self.selection_details = QLabel("")
        self.selection_details.setObjectName("analyticsCaption")
        self.selection_details.setWordWrap(True)
        selection_words.addWidget(self.selection_details)
        bar.addLayout(selection_words, 1)
        self.show_button = QPushButton(words.GRELATIONS_SHOW())
        self.show_button.setObjectName("genreShowTracks")
        self.show_button.setProperty("kind", "primary")
        self.show_button.clicked.connect(self.show_tracks)
        bar.addWidget(self.show_button)
        self.clear_button = QPushButton(words.GRELATIONS_CLEAR())
        self.clear_button.setProperty("kind", "quiet")
        self.clear_button.clicked.connect(self.clear_selection)
        bar.addWidget(self.clear_button)
        self.selection_bar.hide()
        layout.addWidget(self.selection_bar)
        self.tabs.currentChanged.connect(self._tab_changed)

    def _release_threads(self) -> None:
        self._runner.discard()
        for panel in self.panels.values():
            panel.view.release_threads()
        release_threads_before_destruction(self, workers=(self._runner.worker,), wait_ms=0)

    def busy(self) -> bool:
        return self._runner.busy

    # ---- figures ---------------------------------------------------------------------------------
    def set_factory(self, factory: Any, filters: Any = None) -> None:
        """Read the figures from ``factory`` (a session factory) off the GUI thread."""

        self._factory = factory
        self._filters = filters
        self.reload()

    def reload(self) -> None:
        factory, filters = self._factory, self._filters
        if factory is None:
            return
        self.status.setText(words.GRELATIONS_LOADING())
        self.status.show()

        catalog = current_catalog()

        def work(_progress: object) -> RelationFigures:
            with using_catalog(catalog):
                return read_figures(factory, filters)

        def start() -> None:
            self._runner.start("figures", work)

        self._runner.replace_when_idle(start)

    def set_figures(self, figures: RelationFigures) -> None:
        """Show figures read elsewhere (the shell, a test or a preview)."""

        self._figures = figures
        self.status.hide()
        panels = self.panels
        sankey = panels["sankey"]
        if isinstance(sankey, SankeyPanel):
            sankey.set_data(figures.artists, figures.albums)
        for name in ("wheel", "network", "tree"):
            panel = panels[name]
            if isinstance(panel, WheelPanel | NetworkPanel | TreePanel):
                panel.set_data(figures.graph)
        self.figures_ready.emit()

    def figures(self) -> RelationFigures:
        return self._figures

    def _done(self, phase: str, result: object) -> None:
        if phase == "figures" and isinstance(result, RelationFigures):
            self.set_figures(result)
        elif phase == "selection" and isinstance(result, tuple) and len(result) == 2:
            self.drill_requested.emit(result[0], result[1])

    def _failed(self, phase: str, message: str) -> None:
        self.status.setText(
            words.GRELATIONS_READ_ERROR(reason=message)
            if phase == "figures"
            else words.GRELATIONS_OPEN_ERROR(reason=message)
        )
        self.status.show()

    # ---- tabs and selection ---------------------------------------------------------------------
    def current_panel(self) -> RelationPanel:
        return self.panels[TABS[self.tabs.currentIndex()][0]]

    def show_view(self, name: str) -> None:
        for index, (key, _label) in enumerate(TABS):
            if key == name:
                self.tabs.setCurrentIndex(index)

    def _tab_changed(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        self.clear_selection()

    def selection(self) -> RelationSelection | None:
        return self._selection

    def _selected(self, selection: object) -> None:
        self._selection = selection if isinstance(selection, RelationSelection) else None
        if self._selection is None:
            self.selection_bar.hide()
        else:
            show = (
                words.GRELATIONS_SHOW_APPROX
                if self._selection.approximate
                else words.GRELATIONS_SHOW_EXACT
            )
            self.selection_label.setText(self._selection.display_label or self._selection.label)
            self.selection_details.setText("\n".join(self._selection.details[1:4]))
            self.selection_details.setVisible(len(self._selection.details) > 1)
            self.show_button.setText(show(n=self._selection.count))
            self.selection_bar.show()
        self.selection_changed.emit(self._selection)

    def _activated(self, selection: object) -> None:
        self._selected(selection)
        self.show_tracks()

    def clear_selection(self) -> None:
        panel = self.current_panel()
        panel.view.clear_selection()
        self._selected(None)

    def show_tracks(self) -> None:
        """Open the selection's tracks: the drill-down is read off the GUI thread."""

        selection = self._selection
        factory, filters = self._factory, self._filters
        if selection is None or factory is None or not selection.marks:
            return

        def work(_progress: object) -> tuple[object, object]:
            from beatneat.application.genre_history import reads

            chosen = reads.selection(
                factory,
                selection.marks,  # type: ignore[arg-type]
                filters=filters,
                label=selection.label,
                chart=selection.view,
                level=selection.level,
            )
            return dict(chosen.drill), chosen.filters

        def start() -> None:
            self._runner.start("selection", work)

        self._runner.replace_when_idle(start)


__all__ = ["TABS", "RelationFigures", "RelationsPage", "read_figures"]
