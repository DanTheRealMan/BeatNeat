"""The relationship views as views of the Genre explorer (the Analytics tab of the time part).

The explorer's shell (``ui/genres_time_section``, another part) shows one large view at a time
with its own title, a selection panel and **Show N tracks**. It accepts a view from another part
as a ``GenreViewSpec`` whose widget has ``selection_changed(selection | None)`` and
``activated(selection)`` signals (a selection with ``key``, ``label``, ``count``, ``marks`` and
``level``: ``models.RelationSelection``) and a ``load(widget, filters)`` hook called when the view
is shown and when the filters change.

* :class:`RelationExplorerView` is one relationship view without its card frame (the shell
  draws the title): the view's own controls, the view, its legend, note, help and Table.
* :func:`register_relation_views` registers the four views with the shell, given its spec type
  and a session factory: Genres between decades (group Flow), Genre wheel and Taxonomy tree
  (Family tree), Genre network (Network).
* :class:`FiguresLoader` reads the figures once per filter row, Year choice and year range for
  all four views, off the GUI thread (``host.read_figures``), and hands each view its part.

0.8.64: Flow counts its decades by the explorer's Year choice; the year range keeps all four to
the tracks of its years (Flow: the decades it touches); each view says why the choices it does
not follow do not apply, and fills the panel's height.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final, Protocol

from PySide6.QtCore import QCoreApplication, QObject, QSize, Signal
from PySide6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget

from beatneat.ui.genre_relations.help import SUBTITLES, TITLES
from beatneat.ui.genre_relations.host import DEFAULT_BASIS, RelationFigures, read_figures
from beatneat.ui.genre_relations.panels import (
    NetworkPanel,
    RelationPanel,
    SankeyPanel,
    TreePanel,
    WheelPanel,
)
from beatneat.ui.service_task import TaskRunner

# The four views: id and the shell's group.
RELATION_VIEWS: Final[tuple[tuple[str, str], ...]] = (
    ("sankey", "flow"),
    ("wheel", "tree"),
    ("tree", "tree"),
    ("network", "network"),
)
# The height a view asks for above its least (it fills whatever the explorer gives it).
LEAST_EXTRA: Final = 80
# Why each view does not follow a shared choice (its disabled control says it).
WHY_NOT: Final[dict[str, tuple[tuple[str, str], ...]]] = {
    "sankey": (
        ("measure", "Flow has its own Artists or Albums switch, so Count doesn't change it."),
        (
            "level",
            "Flow always follows families from decade to decade, so Families or Styles doesn't "
            "change it.",
        ),
        (
            "played",
            "Flow places each artist by its tracks' own decades, so Played in doesn't apply to "
            "it: it shows every year.",
        ),
    ),
    "wheel": (
        ("measure", "The genre wheel counts tracks, so Count doesn't change it."),
        (
            "level",
            "The genre wheel shows families and their styles together, so Families or Styles "
            "doesn't change it.",
        ),
        (
            "played",
            "The genre wheel counts tracks by their own year, so Played in doesn't apply to it: "
            "it shows every year.",
        ),
    ),
    "tree": (
        ("measure", "The taxonomy tree counts tracks, so Count doesn't change it."),
        (
            "level",
            "The taxonomy tree shows families, their styles and top artists together, so "
            "Families or Styles doesn't change it.",
        ),
        (
            "played",
            "The taxonomy tree counts tracks by their own year, so Played in doesn't apply to "
            "it: it shows every year.",
        ),
    ),
    "network": (
        ("measure", "Network links styles by the tracks they share, so Count doesn't change it."),
        ("level", "Network always shows styles, so Families or Styles doesn't change it."),
        (
            "played",
            "Network links styles by the tracks they share, by their own year, so Played in "
            "doesn't apply to it: it shows every year.",
        ),
    ),
}


class _Section(Protocol):
    def register_view(self, spec: Any) -> None: ...


class FiguresLoader(QObject):
    """One read of the figures per (factory, filters), shared by the views that ask for it."""

    ready = Signal(object, object)
    failed = Signal(object, str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._done)
        self._runner.failed.connect(self._failed)
        self._cache: dict[tuple[int, str], RelationFigures] = {}
        self._wanted: tuple[int, str] | None = None
        # 0.8.64: the request being read now (a failure is that request's, never a newer one's).
        self._running: tuple[int, str] | None = None
        # 0.8.64: bumped by forget(); figures read before it are dropped when they land.
        self._generation = 0

    @staticmethod
    def key(
        factory: Any, filters: Any, basis: str = DEFAULT_BASIS, span: Any = None
    ) -> tuple[int, str]:
        return (id(factory), repr((filters, basis, span)))

    def cached(
        self, factory: Any, filters: Any, basis: str = DEFAULT_BASIS, span: Any = None
    ) -> RelationFigures | None:
        return self._cache.get(self.key(factory, filters, basis, span))

    def request(
        self, factory: Any, filters: Any, basis: str = DEFAULT_BASIS, span: Any = None
    ) -> RelationFigures | None:
        """The figures if read already; otherwise start the read (``ready`` follows)."""

        key = self.key(factory, filters, basis, span)
        found = self._cache.get(key)
        if found is not None:
            return found
        if key == self._wanted and self._runner.busy:
            return None
        self._wanted = key
        generation = self._generation

        def work(_progress: object) -> tuple[tuple[int, str], RelationFigures, int]:
            from beatneat.ui.gui_thread_priority import long_lived_build

            # No full collection of the window's heap while the figures arrive and are adapted.
            with long_lived_build():
                return key, read_figures(factory, filters, basis, span), generation

        def start() -> None:
            self._running = key
            self._runner.start("figures", work)

        self._runner.replace_when_idle(start)
        return None

    def forget(self) -> None:
        """Drop the kept figures (after a write changed the library)."""

        self._cache.clear()
        self._generation += 1
        self._wanted = None  # the next request reads again (never waits for an older read)

    def _done(self, _phase: str, result: object) -> None:
        if not isinstance(result, tuple) or len(result) != 3:
            return
        key, figures, generation = result
        if generation != self._generation:
            return  # read before the library changed: never kept
        if isinstance(figures, RelationFigures):
            if len(self._cache) >= 12:
                self._cache.pop(next(iter(self._cache)))  # the oldest years and filters go
            self._cache[key] = figures
            self.ready.emit(key, figures)

    def _failed(self, _phase: str, message: str) -> None:
        self.failed.emit(self._running, message)


_LOADER: FiguresLoader | None = None


def shared_loader() -> FiguresLoader:
    global _LOADER
    if _LOADER is None:
        _LOADER = FiguresLoader(QCoreApplication.instance())
    return _LOADER


def _panel(name: str) -> RelationPanel:
    panels: dict[str, Callable[[], RelationPanel]] = {
        "sankey": SankeyPanel,
        "wheel": WheelPanel,
        "network": NetworkPanel,
        "tree": TreePanel,
    }
    return panels[name]()


class RelationExplorerView(QWidget):
    """One relationship view as a Genre explorer view (see the module)."""

    selection_changed = Signal(object)
    activated = Signal(object)

    def __init__(
        self, name: str, loader: FiguresLoader | None = None, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.name = name
        self.setObjectName("genreRelationsExplorerView")
        self.setProperty("genreView", name)
        self.panel = _panel(name)
        self.panel.set_framed(False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.panel, 1)
        # The view takes the panel's whole height (the explorer gives it the room below the bar).
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.view = self.panel.view
        self.panel.selection_changed.connect(self.selection_changed)
        self.panel.activated.connect(self.activated)
        self._loader = loader or shared_loader()
        self._loader.ready.connect(self._ready)
        self._loader.failed.connect(self._failed)
        self._wanted: tuple[int, str] | None = None
        # 0.8.64: why the wanted figures could not be read ("" when they could, or still read).
        self._problem = ""

    # The explorer's Table button shows the panel's own table (its figures: the shown range's).
    def show_own_table(self, shown: bool) -> None:
        self.panel.show_table(shown)

    def showing_own_table(self) -> bool:
        return self.panel.showing_table()

    def sizeHint(self) -> QSize:
        # It fills the height the explorer gives it: it asks only for a little more than its
        # least (a taller wish made the panel scroll on a short window).
        hint = super().sizeHint()
        least = self.minimumSizeHint().height()
        return QSize(hint.width(), max(least, min(hint.height(), least + LEAST_EXTRA)))

    def hasHeightForWidth(self) -> bool:
        return False

    def load(
        self, factory: Any, filters: Any, basis: str = DEFAULT_BASIS, span: Any = None
    ) -> None:
        """Show the figures of ``filters`` by the Year choice ``basis`` and in the year range
        ``span`` (read once for all the views, off the GUI thread)."""

        self._wanted = FiguresLoader.key(factory, filters, basis, span)
        self._problem = ""
        figures = self._loader.request(factory, filters, basis, span)
        if figures is not None:
            self.set_figures(figures)
            return
        # 0.8.64: until the new scope's figures arrive, the old ones (chart and table) offer
        # nothing to select or open: their rows are the previous range's.
        self.panel.setEnabled(False)

    def problem(self) -> str:
        """Why the shown scope's figures could not be read ("" when they could)."""

        return self._problem

    def _ready(self, key: object, figures: object) -> None:
        if key == self._wanted and isinstance(figures, RelationFigures):
            self.set_figures(figures)

    def _failed(self, key: object, message: str) -> None:
        if key != self._wanted:
            return  # an older request's failure: the shown scope's read goes on
        self._problem = message or "the read failed"
        self.panel.setEnabled(False)
        note = f"These figures could not be read: {self._problem}"
        self.panel.note_label.setText(note)
        self.panel.note_label.setVisible(True)

    def set_figures(self, figures: RelationFigures) -> None:
        panel = self.panel
        self._problem = ""
        panel.setEnabled(True)
        if isinstance(panel, SankeyPanel):
            panel.set_data(figures.artists, figures.albums)
        elif isinstance(panel, WheelPanel | NetworkPanel | TreePanel):
            panel.set_data(figures.graph)


def register_relation_views(
    section: _Section,
    spec_type: Callable[..., Any],
    factory: Any,
    *,
    loader: FiguresLoader | None = None,
) -> list[str]:
    """Register the four views with the explorer's shell (``spec_type`` is its
    ``GenreViewSpec``); returns their ids."""

    shared = loader or shared_loader()
    names: list[str] = []
    for name, group in RELATION_VIEWS:

        def build(_section: object, name: str = name) -> QWidget:
            return RelationExplorerView(name, shared)

        def load(
            widget: QWidget, filters: Any, basis: str = DEFAULT_BASIS, years: Any = None
        ) -> None:
            if isinstance(widget, RelationExplorerView):
                widget.load(factory, filters, basis, years)

        section.register_view(
            spec_type(
                view=name,
                title=TITLES[name],
                description=SUBTITLES[name],
                build=build,
                group=group,
                uses_level=False,
                # Flow places each artist by the decade of the Year choice; the other three
                # count by year only through the year range.
                uses_basis=name == "sankey",
                uses_measure=False,
                load=load,
                why_not=WHY_NOT[name],
                fills=True,
                load_years=True,
            )
        )
        names.append(name)
    return names


__all__ = [
    "RELATION_VIEWS",
    "WHY_NOT",
    "FiguresLoader",
    "RelationExplorerView",
    "register_relation_views",
    "shared_loader",
]
