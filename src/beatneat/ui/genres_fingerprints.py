"""The Genre explorer's fingerprints: every artist drawn on the same wheel of styles.

Seven families own the wheel, each with up to three spokes, its most common styles. A spoke's
length grows with the square root of the share of the artist's songs in that style, from a small
inner circle to the rim, on one scale for every artist. The pale sector behind a family's spokes is
the whole family on that scale, also its songs known only by the family's name, and its outer arc
fills with the same share. The ring in the middle fills with the songs the wheel does not hold.

Beside the board: how to read a fingerprint, and the artists most like the selected one. The search
finds any artist, album or song of the library and pins its fingerprint first.
"""

from __future__ import annotations

import html
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QKeyEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.domain.genre_fingerprints import (
    FINGERPRINT_SPOKES,
    LEAST_ON_WHEEL,
    FingerprintPin,
    FingerprintSort,
    FingerprintSpoke,
    GenreShape,
    likeness_pct,
    wheel_name,
)
from beatneat.messages import display_number, viewing_draft
from beatneat.ui import review_messages as msg
from beatneat.ui.documentation_rendering import FlowLayout
from beatneat.ui.genres_music_search import MusicSearch
from beatneat.ui.genres_rows import RowFacts, RowList
from beatneat.ui.genres_segmented import Segmented
from beatneat.ui.genres_time_charts import (
    GenreChart,
    Pick,
    PickKey,
    TableModel,
    Target,
)
from beatneat.ui.genres_time_models import share_text
from beatneat.ui.genres_time_style import FamilyColours, faded, theme_of, tokens_of
from beatneat.ui.widget_paint import widget_painter

type Drill = dict[str, Any]
# The smallest card, and how many artists each Show more adds.
CARD_SIDE: Final = 132.0
ARTISTS_SHOWN: Final = 24
# The wheel in its own units: 44 from the centre to the edge of the card's picture.
_UNIT: Final = 44.0
_INNER: Final = 8.0
_RIM: Final = 38.5
_ARC: Final = 41.5
_RING: Final = 5.0
# The angle left free at each end of a family's arc.
_GAP: Final = 0.10
_SIDE: Final = 284
# The pick kind of a pinned album ("album" is an album of the band view, with its lane).
PINNED_ALBUM: Final = "pinned album"
# Below this share of the songs the selected artist's styles say little (the card tells so).
_FEW_STYLES: Final = 0.2


@dataclass(frozen=True, slots=True)
class FingerprintView:
    """One card: an artist, or a pinned ``kind`` ``album`` (its artist is ``by``). A pinned song
    is its artist's card, with the spokes and families of that song marked."""

    key: str
    name: str
    tracks: int
    families: tuple[tuple[str, str, float], ...]
    genres: tuple[tuple[str, float], ...] = ()
    mark: object | None = None
    drill: Drill | None = None
    spoke_shares: tuple[float, ...] = ()
    outside_share: float = 0.0
    family_shares: tuple[float, ...] = ()
    shape: GenreShape = field(default_factory=GenreShape)
    kind: str = "artist"
    by: str = ""
    song: str = ""
    song_spokes: tuple[int, ...] = ()
    song_families: tuple[str, ...] = ()

    @property
    def pick_key(self) -> PickKey:
        return (self.kind if self.kind == "artist" else PINNED_ALBUM, self.key)

    def coverage(self) -> str:
        return msg.GCARDS_OUTSIDE(percent=f"{self.outside_share * 100:.0f}")

    def pick(self) -> Pick | None:
        if not self.tracks or (self.mark is None and self.drill is None):
            return None
        return Pick(
            self.pick_key,
            self.name,
            self.tracks,
            self.drill,
            marks=() if self.mark is None else (self.mark,),
            detail=msg.GCARDS_BY(artist=self.by) if self.kind == "album" and self.by else "",
        )


@dataclass(frozen=True, slots=True)
class FingerprintsFigure:
    """The artists with the most songs, the wheel they share and the cards asked for by name
    (``pinned``, in the order of the pins)."""

    artists: tuple[FingerprintView, ...]
    families: tuple[str, ...] = ()
    spokes: tuple[FingerprintSpoke, ...] = FINGERPRINT_SPOKES
    family_labels: Mapping[str, str] = field(default_factory=dict)
    wheel_families: tuple[str, ...] = ()
    pinned: tuple[FingerprintView, ...] = ()

    @property
    def empty(self) -> bool:
        return not self.artists and not self.pinned

    @property
    def wheel(self) -> tuple[str, ...]:
        return self.wheel_families or tuple(dict.fromkeys(spoke.family for spoke in self.spokes))

    def family_label(self, family: str) -> str:
        return self.family_labels.get(family, family.capitalize())


# ---- the wheel ----------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class WheelShape:
    """Where everything stands, in radians clockwise from the top: each spoke's angle and each
    family's sector (its first and last angle)."""

    spokes: tuple[float, ...]
    sectors: tuple[tuple[str, float, float], ...]

    def spoke_at(self, angle: float) -> int | None:
        """The spoke nearest to ``angle`` within its own family's sector."""

        turn = math.tau
        place = self.family_at(angle)
        if place is None:
            return None
        _family, first, last = self.sectors[place]
        own = [i for i, at in enumerate(self.spokes) if (at - first) % turn <= last - first]
        return min(
            own,
            key=lambda i: abs((self.spokes[i] - angle + math.pi) % turn - math.pi),
            default=None,
        )

    def family_at(self, angle: float) -> int | None:
        return next(
            (
                index
                for index, (_family, first, last) in enumerate(self.sectors)
                if (angle - first) % math.tau <= last - first
            ),
            None,
        )


def wheel_shape(spokes: Sequence[FingerprintSpoke], families: Sequence[str]) -> WheelShape:
    """Equal sectors, the first one centred at the top, each with its spokes side by side."""

    if not families:
        return WheelShape((), ())
    sector = math.tau / len(families)
    angles: dict[int, float] = {}
    sectors = []
    for place, family in enumerate(families):
        middle = place * sector
        sectors.append((family, middle - sector / 2, middle + sector / 2))
        own = [index for index, spoke in enumerate(spokes) if spoke.family == family]
        for position, index in enumerate(own):
            angles[index] = middle + (position - (len(own) - 1) / 2) * sector / 4
    return WheelShape(tuple(angles[index] for index in sorted(angles)), tuple(sectors))


def spoke_length(share: float) -> float:
    """A spoke's end, from the centre, in the wheel's units: the square root of its share, from
    the inner circle (0) to the rim (all songs)."""

    return _INNER + (_RIM - _INNER) * math.sqrt(min(1.0, max(0.0, share)))


def _at(centre: QPointF, angle: float, radius: float) -> QPointF:
    return centre + QPointF(math.sin(angle), -math.cos(angle)) * radius


def _circle(centre: QPointF, radius: float) -> QRectF:
    return QRectF(centre.x() - radius, centre.y() - radius, 2 * radius, 2 * radius)


def _arc(painter: QPainter, centre: QPointF, radius: float, first: float, sweep: float) -> None:
    start, turn = (
        round((90 - math.degrees(first)) * 16),
        round(-math.degrees(sweep) * 16),
    )
    painter.drawArc(_circle(centre, radius), start, turn)


def paint_wheel(
    painter: QPainter,
    tokens: Mapping[str, str],
    colours: FamilyColours,
    shape: WheelShape,
    figure: FingerprintsFigure,
    centre: QPointF,
    unit: float,
    artist: FingerprintView | None = None,
) -> None:
    """The shared wheel and, with ``artist``, that artist's shares on it."""

    painter.save()
    painter.setBrush(Qt.BrushStyle.NoBrush)
    cap = Qt.PenCapStyle.FlatCap
    solid = Qt.PenStyle.SolidLine
    axis = QColor(tokens["muted"])
    axis.setAlpha(80)
    painter.setPen(QPen(axis, 1))
    for angle in shape.spokes:
        painter.drawLine(_at(centre, angle, _INNER * unit), _at(centre, angle, _RIM * unit))
    for place, (family, first, last) in enumerate(shape.sectors):
        sweep = last - first - 2 * _GAP
        colour = colours.family(family)
        if artist is None:
            painter.setPen(QPen(colour, 3 * unit, solid, cap))
            _arc(painter, centre, _ARC * unit, first + _GAP, sweep)
            continue
        share = artist.family_shares[place] if place < len(artist.family_shares) else 0.0
        if share > 0:
            # Behind the spokes, the whole family on the spokes' own scale.
            outside, inside = spoke_length(share) * unit, _INNER * unit
            begin, turn = 90 - math.degrees(first + _GAP), -math.degrees(sweep)
            path = QPainterPath()
            path.arcMoveTo(_circle(centre, outside), begin)
            path.arcTo(_circle(centre, outside), begin, turn)
            path.arcTo(_circle(centre, inside), begin + turn, -turn)
            path.closeSubpath()
            painter.fillPath(path, faded(colour, 0.26))
        faint = QColor(tokens["muted"])
        faint.setAlpha(70)
        painter.setPen(QPen(faint, max(1.0, 1.1 * unit), solid, cap))
        _arc(painter, centre, _ARC * unit, first + _GAP, sweep)
        if share > 0:
            painter.setPen(QPen(colour, max(2.0, 3 * unit), solid, cap))
            _arc(painter, centre, _ARC * unit, first + _GAP, sweep * min(1.0, share))
        if family in artist.song_families:
            # A pinned song's family: a line outside the arc, as its spokes have an outline.
            painter.setPen(QPen(QColor(tokens["text"]), max(1.5, 1.2 * unit), solid, cap))
            _arc(painter, centre, (_ARC + 2.4) * unit, first + _GAP, sweep)
    if artist is not None:
        round_cap = Qt.PenCapStyle.RoundCap
        width = max(3.0, 5 * unit)
        for index, angle in enumerate(shape.spokes):
            share = artist.spoke_shares[index] if index < len(artist.spoke_shares) else 0.0
            marked = index in artist.song_spokes
            if share <= 0 and not marked:
                continue
            # The round ends stand inside the spoke's length; the smallest share is a dot.
            near = _INNER * unit + width / 2
            far = max(near + 0.01, spoke_length(share) * unit - width / 2)
            start, end = _at(centre, angle, near), _at(centre, angle, far)
            if marked:
                painter.setPen(QPen(QColor(tokens["text"]), width + 3, solid, round_cap))
                painter.drawLine(start, end)
            colour = colours.family(figure.spokes[index].family)
            painter.setPen(QPen(colour, width, solid, round_cap))
            painter.drawLine(start, end)
        ring = QColor(tokens["muted"])
        painter.setPen(QPen(axis, max(1.0, 1.1 * unit), solid, cap))
        painter.drawEllipse(centre, _RING * unit, _RING * unit)
        if artist.outside_share > 0:
            painter.setPen(QPen(ring, max(1.5, 2.2 * unit), solid, cap))
            _arc(
                painter,
                centre,
                _RING * unit,
                0.0,
                math.tau * min(1.0, artist.outside_share),
            )
    painter.restore()


class FingerprintKey(QWidget):
    """The key to the wheel: each family's arc and spokes with its name."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("genresFingerprintKey")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._figure: FingerprintsFigure | None = None

    def set_figure(self, figure: FingerprintsFigure | None) -> None:
        self._figure = figure
        names = self.names()
        if figure is not None and viewing_draft():
            # The rim uses short names, but the spoken and hover keys have room for all of it.
            names = [figure.family_label(family) for family in figure.wheel]
        self.setAccessibleName(msg.GCARDS_KEY())
        self.setAccessibleDescription(
            msg.GCARDS_CLOCKWISE(first=names[0], rest=", ".join(names[1:])) if names else ""
        )
        self.setToolTip(self.accessibleDescription())
        self.updateGeometry()
        self.update()

    def names(self) -> list[str]:
        figure = self._figure
        return [wheel_name(figure.family_label(f)) for f in figure.wheel] if figure else []

    def _line(self) -> float:
        return QFontMetricsF(self._font()).height()

    def _font(self) -> QFont:
        font = QFont(self.font())
        font.setPointSizeF(max(6.0, font.pointSizeF() * 0.9))
        return font

    def sizeHint(self) -> QSize:
        return QSize(220, round(112 * max(1.0, self._line() / 15) + 2 * self._line() + 8))

    def minimumSizeHint(self) -> QSize:
        return QSize(200, self.sizeHint().height())

    def labels(self) -> list[tuple[str, QRectF]]:
        """Each family's name and where it stands outside its arc."""

        figure = self._figure
        if figure is None:
            return []
        metrics = QFontMetricsF(self._font())
        radius = self._radius()
        centre = QRectF(self.rect()).center()
        shape = wheel_shape(figure.spokes, figure.wheel)
        found = []
        for name, (_family, first, last) in zip(self.names(), shape.sectors, strict=True):
            angle = (first + last) / 2
            width, height = metrics.horizontalAdvance(name) + 2, metrics.height()
            # The label's box touches the circle just outside the arcs at its nearest point.
            reach = radius + 4
            at = _at(centre, angle, reach)
            x = at.x() + math.sin(angle) * width / 2
            y = at.y() - math.cos(angle) * height / 2
            found.append((name, QRectF(x - width / 2, y - height / 2, width, height)))
        return found

    def _radius(self) -> float:
        return max(20.0, (self.height() - 2 * self._line() - 8) / 2)

    def paintEvent(self, event: QPaintEvent) -> None:
        figure = self._figure
        if figure is None or not figure.wheel:
            return
        tokens = tokens_of(self)
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            paint_wheel(
                painter,
                tokens,
                FamilyColours(figure.families, theme_of(self)),
                wheel_shape(figure.spokes, figure.wheel),
                figure,
                QRectF(self.rect()).center(),
                self._radius() / _UNIT,
            )
            painter.setFont(self._font())
            painter.setPen(QColor(tokens["text"]))
            for name, box in self.labels():
                bounds = box.intersected(QRectF(self.rect()))
                label = QFontMetricsF(self._font()).elidedText(
                    name, Qt.TextElideMode.ElideRight, bounds.width()
                )
                painter.drawText(bounds, int(Qt.AlignmentFlag.AlignCenter), label)


# ---- the board ----------------------------------------------------------------------------
class FingerprintsChart(GenreChart):
    """The board of fingerprints: the pinned ones first, then the artists (see the module)."""

    title = "Genre fingerprints"
    likeness_changed = Signal()
    # The pick key of a pinned card to remove.
    unpinned = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._figure: FingerprintsFigure | None = None
        self.title = msg.GCARDS_TITLE()
        self._shape = WheelShape((), ())
        self._diameter = 0.0
        self._every: tuple[FingerprintView, ...] = ()
        self._artists: tuple[FingerprintView, ...] = ()
        self._shown = ARTISTS_SHOWN
        self._sort: FingerprintSort = "tracks"
        self._anchor: FingerprintView | None = None
        self._scores: Mapping[PickKey, float] = {}
        self._removers: list[QToolButton] = []

    def set_figure(self, figure: FingerprintsFigure | None) -> None:
        self._figure = figure
        self._shape = (
            wheel_shape(figure.spokes, figure.wheel) if figure is not None else WheelShape((), ())
        )
        self._reorder(new_figure=True)

    def set_sort(self, sort: FingerprintSort) -> None:
        if sort != self._sort:
            self._sort = sort
            self._reorder()

    def set_selected_keys(self, keys: frozenset[PickKey]) -> None:
        if keys != self.selected_keys():
            super().set_selected_keys(keys)
            self._reorder()

    # -- which artists, in which order ------------------------------------------------------------
    def pinned(self) -> tuple[FingerprintView, ...]:
        """The pinned cards, each once."""

        figure = self._figure
        found: dict[PickKey, FingerprintView] = {}
        for artist in figure.pinned if figure else ():
            found.setdefault(artist.pick_key, artist)
        return tuple(found.values())

    def _reorder(self, *, new_figure: bool = False) -> None:
        previous = self._artists
        focus = previous[self._focus].pick_key if self._focus < len(previous) else None
        figure = self._figure
        pinned = self.pinned()
        held = {artist.pick_key for artist in pinned}
        artists = [item for item in (figure.artists if figure else ()) if item.pick_key not in held]
        every = [*pinned, *artists]
        selected = [artist for artist in every if artist.pick_key in self.selected_keys()]
        self._anchor = selected[0] if len(selected) == 1 else None
        self._scores = self._scored(every)
        if self._sort == "similarity" and self._anchor is not None:
            anchor, scores = self._anchor, self._scores
            artists.sort(
                key=lambda artist: (
                    artist is not anchor,
                    artist.pick_key not in scores,
                    -scores.get(artist.pick_key, 0.0),
                )
            )
        self._every = (*pinned, *artists)
        self._artists = self._every[: len(pinned) + self._shown]
        if new_figure or self._artists != previous:
            self._figure_changed()
            if focus is not None:
                self._focus = next(
                    (i for i, item in enumerate(self._artists) if item.pick_key == focus),
                    0,
                )
        else:
            self.update()
        self.likeness_changed.emit()

    def _scored(self, every: Sequence[FingerprintView]) -> Mapping[PickKey, float]:
        anchor, figure = self._anchor, self._figure
        if anchor is None or figure is None or len(figure.spokes) < 3:
            return {}
        return {
            artist.pick_key: score
            for artist in every
            if artist is not anchor
            and (score := likeness_pct(anchor.shape, artist.shape)) is not None
        }

    def more_artists(self) -> int:
        """How many artists Show more would add."""

        return min(ARTISTS_SHOWN, len(self._every) - len(self._artists))

    def show_more(self) -> None:
        self._shown += ARTISTS_SHOWN
        self._reorder()

    def choose(self, key: PickKey) -> None:
        """Select the artist of ``key`` alone, bringing its card onto the board."""

        place = next((i for i, item in enumerate(self._every) if item.pick_key == key), None)
        if place is None:
            return
        while place >= len(self._artists) and self.more_artists():
            self._shown += ARTISTS_SHOWN
            self._reorder()
        pick = self._every[place].pick()
        if pick is not None:
            self.picked.emit(pick, False)

    # -- likeness ---------------------------------------------------------------------------------
    @property
    def anchor(self) -> FingerprintView | None:
        return self._anchor

    def closest(self, count: int = 5) -> list[tuple[FingerprintView, float]]:
        """The artists most like the selected one, the likest first."""

        scored = [
            (artist, self._scores[artist.pick_key])
            for artist in self._every
            if artist.pick_key in self._scores
        ]
        return sorted(scored, key=lambda item: -item[1])[:count]

    def likeness_problem(self) -> str:
        """Why nothing is compared, or what to mind about the comparison."""

        anchor, figure = self._anchor, self._figure
        if figure is None or len(figure.spokes) < 3:
            return ""
        if anchor is None:
            return msg.GCARDS_SELECT()
        if not anchor.shape.comparable:
            return msg.GCARDS_TOO_FEW(
                share=share_text(anchor.shape.on_wheel),
                minimum=share_text(LEAST_ON_WHEEL),
            )
        if not self._scores:
            return msg.GCARDS_NO_OTHER()
        if anchor.shape.styled < _FEW_STYLES:
            return msg.GCARDS_MOSTLY(share=share_text(anchor.shape.styled))
        return ""

    @property
    def figure(self) -> FingerprintsFigure | None:
        return self._figure

    def has_figure(self) -> bool:
        return self._figure is not None and not self._figure.empty

    # -- layout -----------------------------------------------------------------------------------
    def _text_lines(self) -> int:
        return 3 if any(self._third_line(artist) for artist in self._artists) else 2

    def _cell_height(self, side: float) -> float:
        return side + self._line() * self._text_lines() + 14

    def _grid(self) -> tuple[int, float]:
        """As many columns as give every card its smallest size; larger cards where all of them
        still fit the height the panel offers."""

        count = max(1, len(self._artists))
        smallest = CARD_SIDE * max(1.0, self._scale())
        most = max(1, int(self.width() // (smallest + 8)))
        for columns in range(1, most):
            side = min(smallest * 1.85, self.width() / columns - 8)
            if math.ceil(count / columns) * self._cell_height(side) <= self._available:
                return columns, side
        return most, min(smallest * 1.4, max(1.0, self.width() / most - 8))

    def preferred_height(self) -> int:
        if self._figure is None or self._figure.empty:
            return round(self._line() * 4)
        columns, side = self._grid()
        return round(math.ceil(len(self._artists) / columns) * self._cell_height(side))

    def _relayout(self) -> None:
        self._targets = []
        if self._figure is None or self.width() <= 0:
            self._place_removers()
            return
        columns, side = self._grid()
        self._diameter = side * 0.94
        cell_height = self._cell_height(side)
        width = self.width() / columns
        for index, artist in enumerate(self._artists):
            row, column = divmod(index, columns)
            rect = QRectF(column * width, row * cell_height, width, cell_height)
            self._targets.append(
                Target(
                    artist.pick(),
                    rect.adjusted(3, 3, -3, -3),
                    row=row,
                    column=index,
                    centre=QPointF(rect.center().x(), rect.top() + side / 2 + 5),
                )
            )
        self._place_removers()

    def _place_removers(self) -> None:
        """A remove button in the corner of every pinned card."""

        pinned = self.pinned() if self._targets else ()
        while len(self._removers) < len(pinned):
            button = QToolButton(self)
            button.setObjectName("genresFingerprintRemove")
            button.setText("\N{MULTIPLICATION SIGN}")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, own=button: self._remove(own))
            self._removers.append(button)
        side = max(24, round(self._line() + 6))
        for index, button in enumerate(self._removers):
            button.setVisible(index < len(pinned))
            if index >= len(pinned):
                continue
            artist = pinned[index]
            rect = self._targets[index].rect
            button.setProperty("fingerprint", artist.pick_key)
            words = msg.GCARDS_REMOVE(artist=artist.name)
            button.setAccessibleName(words)
            button.setToolTip(msg.GCARDS_DELETE(words=words))
            button.setGeometry(round(rect.right()) - side - 2, round(rect.top()) + 2, side, side)

    def _remove(self, button: QToolButton) -> None:
        self.unpinned.emit(tuple(button.property("fingerprint")))

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in {Qt.Key.Key_Delete, Qt.Key.Key_Backspace}:
            held = {artist.pick_key for artist in self.pinned()}
            if self._focus < len(self._artists) and self._artists[self._focus].pick_key in held:
                self.unpinned.emit(self._artists[self._focus].pick_key)
            event.accept()
            return
        super().keyPressEvent(event)

    # -- drawing ----------------------------------------------------------------------------------
    def _third_line(self, artist: FingerprintView) -> str:
        if not artist.tracks:
            return msg.GCARDS_NO_SONGS()
        if artist.song:
            return msg.GCARDS_MARKED(song=artist.song)
        if artist.kind == "album":
            return msg.GCARDS_ALBUM_BY(artist=artist.by) if artist.by else msg.GCARDS_ALBUM()
        return ""

    def _paint(self, painter: QPainter, tokens: dict[str, str]) -> None:
        figure = self._figure
        if figure is None:
            return
        colours = self.colours(figure.families)
        outer = self._diameter / 2
        small = self._small_font()
        bold = QFont(self.font())
        bold.setWeight(QFont.Weight.DemiBold)
        centred = int(Qt.AlignmentFlag.AlignHCenter)
        elide = Qt.TextElideMode.ElideRight
        # A long board draws the cards in sight.
        seen = QRectF(self.visibleRegion().boundingRect())
        for index, target in enumerate(self._targets):
            if not seen.isEmpty() and not seen.intersects(target.rect):
                continue
            artist = self._artists[target.column]
            if index == self._hover:
                painter.fillRect(target.rect, QColor(tokens["raised"]))
            if len(figure.spokes) < 3:
                self._paint_bars(painter, artist, figure, target.centre, outer, tokens)
            else:
                paint_wheel(
                    painter,
                    tokens,
                    colours,
                    self._shape,
                    figure,
                    target.centre,
                    outer / _UNIT,
                    artist,
                )
            line = self._line()
            box = QRectF(target.rect.left() + 2, 0, target.rect.width() - 4, line)
            box.moveTop(target.centre.y() + outer + 4)
            painter.setFont(bold)
            painter.setPen(QColor(tokens["text"]))
            name = QFontMetricsF(bold).elidedText(artist.name, elide, box.width())
            painter.drawText(box, centred, name)
            painter.setFont(small)
            painter.setPen(QColor(tokens["muted"]))
            words = [msg.GCARDS_TRACKS(n=artist.tracks)]
            if not any(artist.spoke_shares) and not any(artist.family_shares):
                words = [self._empty_caption()] if artist.tracks else words
            words.append(self._third_line(artist))
            metrics = QFontMetricsF(small)
            for text in words:
                box.translate(0, line)
                painter.drawText(box, centred, metrics.elidedText(text, elide, box.width()))
            painter.setFont(self.font())
            # The others stay as they are: the selected one is there to be compared with them.
            if self._is_selected(target):
                self._paint_selected(painter, tokens, target.rect)

    def _empty_caption(self) -> str:
        count = len(self._figure.spokes) if self._figure else 0
        if count == 0:
            return msg.GCARDS_NO_STYLES()
        return msg.GCARDS_NONE(n=count) if count != 1 else msg.GCARDS_SINGLE_STYLE()

    def _paint_bars(
        self,
        painter: QPainter,
        artist: FingerprintView,
        figure: FingerprintsFigure,
        centre: QPointF,
        outer: float,
        tokens: dict[str, str],
    ) -> None:
        """One or two styles make no shape: their shares as bars."""

        colours = self.colours(figure.families)
        painter.setFont(self._small_font())
        for i, spoke in enumerate(figure.spokes):
            share = artist.spoke_shares[i] if i < len(artist.spoke_shares) else 0.0
            y = centre.y() - outer + i * outer
            painter.setPen(QColor(tokens["text"]))
            painter.drawText(
                QRectF(centre.x() - outer, y, outer * 2, self._line() * 2),
                int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
                f"{spoke.label} {share_text(share)}",
            )
            bar = QRectF(centre.x() - outer, y + self._line() * 2, outer * 2, 10)
            painter.fillRect(bar, QColor(tokens["raised"]))
            bar.setWidth(bar.width() * share)
            painter.fillRect(bar, colours.family(spoke.family))

    # -- words ------------------------------------------------------------------------------------
    def _pointer_tooltip(self, index: int, position: QPointF) -> str:
        figure = self._figure
        target = self._targets[index]
        offset = position - target.centre
        unit = self._diameter / 2 / _UNIT
        radius = math.hypot(offset.x(), offset.y()) / unit if unit else 0.0
        if figure is None or len(figure.spokes) < 3 or radius > _UNIT + 1:
            return self.tooltip_html(index)
        artist = self._artists[target.column]
        angle = math.atan2(offset.x(), -offset.y()) % math.tau
        if radius < _INNER - 1:
            found = msg.GCARDS_OTHERS(share=share_text(artist.outside_share))
        elif radius > _RIM + 0.5:
            place = self._shape.family_at(angle)
            if place is None or place >= len(artist.family_shares):
                return self.tooltip_html(index)
            label = figure.family_label(figure.wheel[place])
            found = msg.GCARDS_FAMILY(name=label, share=share_text(artist.family_shares[place]))
        else:
            spoke = self._shape.spoke_at(angle)
            if spoke is None:
                return self.tooltip_html(index)
            share = artist.spoke_shares[spoke] if spoke < len(artist.spoke_shares) else 0.0
            found = f"{figure.spokes[spoke].label} {share_text(share)}"
            if spoke in artist.song_spokes:
                found += msg.GCARDS_SONG_STYLE(song=artist.song)
        return f"<b>{html.escape(found)}</b><br>{html.escape(artist.name)}"

    def tooltip_html(self, index: int) -> str:
        figure = self._figure
        if figure is None or not 0 <= index < len(self._targets):
            return ""
        artist = self._artists[self._targets[index].column]
        name = (
            artist.name
            if artist.kind == "artist"
            else msg.GCARDS_ALBUM_NAME(album=artist.name, artist=artist.by)
        )
        lines = [f"<b>{msg.GCARDS_TRACK_TOTAL(n=artist.tracks)}</b>", html.escape(name)]
        if artist.pick_key in self._scores:
            lines.append(msg.GCARDS_LIKENESS(score=f"{self._scores[artist.pick_key]:.0f}"))
        if artist.song:
            lines.append(html.escape(msg.GCARDS_MARKED_GENRE(song=artist.song)))
        lines.extend(html.escape(line) for line in self._spoke_labels(artist))
        lines.append(artist.coverage())
        lines.extend(
            html.escape(f"{share_text(share)} {label}") for _f, label, share in artist.families[:5]
        )
        if artist.genres:
            lines.append(
                html.escape(
                    msg.GCARDS_GENRES(names=", ".join(label for label, _s in artist.genres[:5]))
                )
            )
        lines.extend(html.escape(text) for text in self._actions_text(self._targets[index].pick))
        return "<br>".join(lines)

    def _spoke_labels(self, artist: FingerprintView) -> tuple[str, ...]:
        if self._figure is None:
            return ()
        return tuple(
            f"{spoke.label} {share_text(share)}"
            for spoke, share in zip(self._figure.spokes, artist.spoke_shares, strict=False)
            if share
        ) or (self._empty_caption(),)

    def _family_labels(self, artist: FingerprintView) -> tuple[str, ...]:
        figure = self._figure
        if figure is None:
            return ()
        return tuple(
            f"{figure.family_label(family)} {share_text(share)}"
            for family, share in zip(figure.wheel, artist.family_shares, strict=False)
            if share
        )

    def describe(self) -> str:
        figure = self._figure
        if figure is None or figure.empty:
            return self.empty_text()
        return " ".join(
            f"{a.name}: {', '.join((*self._family_labels(a), *self._spoke_labels(a)))}."
            for a in self._artists[:10]
        )

    def redrawn_picks(self, wanted: Sequence[Pick]) -> Any:
        return (pick for artist in self._every if (pick := artist.pick()) is not None)

    def table_model(self) -> TableModel:
        """Every artist read, also those Show more would add, and the pinned ones."""

        if self._figure is None:
            return TableModel((), (), ())
        rows: list[tuple[tuple[str, float | str], ...]] = []
        picks: list[tuple[Pick | None, ...]] = []
        for artist in self._every:
            mix_text = ", ".join(
                f"{label} {share_text(share)}" for _f, label, share in artist.families
            )
            name = artist.name if artist.kind == "artist" else msg.GBOARDS_ALBUM(name=artist.name)
            source = artist.name if artist.kind == "artist" else f"{artist.name} (album)"
            score = self._scores.get(artist.pick_key)
            rows.append(
                (
                    (name, source.casefold()),
                    (display_number(artist.tracks), float(artist.tracks)),
                    (mix_text, mix_text),
                    (", ".join(label for label, _s in artist.genres[:5]), ""),
                    (", ".join(self._spoke_labels(artist)), ""),
                    (share_text(artist.outside_share), artist.outside_share),
                    ("", -1.0) if score is None else (f"{score:.0f}%", score),
                )
            )
            pick = artist.pick()
            picks.append((pick, pick, None, None, None, None, None))
        headings = (
            "Artist",
            "Tracks",
            "Families",
            "Genres",
            "Spokes",
            "Other or no genres",
            "Likeness",
        )
        return TableModel(headings, tuple(rows), tuple(picks))


# ---- the view -----------------------------------------------------------------------------
class FingerprintsView(QWidget):
    """The fingerprints with their sort, the search, how to read them and who is alike."""

    # A choice of the search, and the pick key of a pinned card to remove.
    pin_wanted = Signal(object)
    unpin_wanted = Signal(object)
    # The cards moved beside the board or below it.
    arranged = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self._head = QWidget()
        self._head.setObjectName("genresFingerprintBar")
        self._head.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        head = FlowLayout(self._head, fit_width=True)
        self.sort = Segmented(
            "genreFingerprintSort",
            msg.GCARDS_SORT(),
            (("tracks", msg.GCARDS_MOST()), ("similarity", msg.GCARDS_SIMILAR())),
        )
        self.search = MusicSearch(msg.GCARDS_FIND())
        head.addWidget(self.sort)
        head.addWidget(self.search)
        layout.addWidget(self._head)
        self.chart = FingerprintsChart()
        self.more = QPushButton()
        self.more.setObjectName("genresFingerprintMore")
        self.more.setMinimumHeight(28)
        self.board = QWidget()
        self.board.setObjectName("genresFingerprintBoard")
        board = QVBoxLayout(self.board)
        board.setContentsMargins(0, 0, 0, 0)
        board.setSpacing(8)
        board.addWidget(self.chart)
        more = QHBoxLayout()
        more.addStretch(1)
        more.addWidget(self.more)
        more.addStretch(1)
        board.addLayout(more)
        self.side = QWidget()
        self.side.setObjectName("genresFingerprintSide")
        self._cards = QBoxLayout(QBoxLayout.Direction.TopToBottom, self.side)
        self._cards.setContentsMargins(0, 0, 0, 0)
        self._cards.setSpacing(20)
        self.how = self._card(msg.GCARDS_READ())
        self.key_wheel = FingerprintKey()
        self.how_text = self._words("genresFingerprintHow")
        how = self.how.layout()
        likeness = QWidget()
        likeness.setObjectName("genresFingerprintCard")
        column = QVBoxLayout(likeness)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        self.closest_title = self._words("genresFingerprintHeading")
        self.closest = RowList(self.chart.choose, "genreFingerprintClosest")
        self.closest_note = self._words("genresFingerprintNote")
        self.explanation = self._words("genresFingerprintExplanation")
        for widget in (
            self.closest_title,
            self.closest,
            self.closest_note,
            self.explanation,
        ):
            column.addWidget(widget)
        column.addStretch(1)
        if isinstance(how, QVBoxLayout):
            how.addWidget(self.key_wheel)
            how.addWidget(self.how_text)
            how.addStretch(1)
        self._cards.addWidget(self.how, 1, Qt.AlignmentFlag.AlignTop)
        self._cards.addWidget(likeness, 1, Qt.AlignmentFlag.AlignTop)
        self._columns = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._columns.setSpacing(20)
        self._columns.addWidget(self.board, 1, Qt.AlignmentFlag.AlignTop)
        self._columns.addWidget(self.side, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(self._columns, 1)
        self.sort.changed.connect(self._sort_changed)
        self.more.clicked.connect(self.chart.show_more)
        self.chart.likeness_changed.connect(self._refresh)
        self.chart.unpinned.connect(self.unpin_wanted)
        self.search.chosen.connect(self.pin_wanted)
        self._room = 0
        self._refresh()

    def _card(self, title: str) -> QWidget:
        card = QWidget()
        card.setObjectName("genresFingerprintCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        heading = self._words("genresFingerprintHeading")
        heading.setText(title)
        heading.setAccessibleName(title)
        layout.addWidget(heading)
        return card

    @staticmethod
    def _words(name: str) -> QLabel:
        label = QLabel()
        label.setObjectName(name)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        return label

    def set_figure(self, figure: FingerprintsFigure | None) -> None:
        self.chart.set_figure(figure)
        self.key_wheel.set_figure(figure)
        names = self.key_wheel.names()
        text = ""
        if names:
            text = msg.GCARDS_GUIDE(first=names[0]) + "\n" + msg.GCARDS_SCALE()
        self.how_text.setText(text)
        self.how.setVisible(bool(names) and figure is not None and len(figure.spokes) >= 3)

    def _sort_changed(self, value: str) -> None:
        self.chart.set_sort("similarity" if value == "similarity" else "tracks")

    def show_table(self, shown: bool) -> None:
        self.board.setVisible(not shown)
        self.side.setVisible(not shown)

    def set_available_height(self, height: int) -> None:
        self._room = height
        self.chart.set_available_height(max(0, height - self._head.sizeHint().height() - 8))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._arrange()

    def minimumSizeHint(self) -> QSize:
        return QSize(280, super().minimumSizeHint().height())

    def closest_line(self) -> str:
        """The likest three for the Selection panel, while their card is far below the board."""

        closest = self.chart.closest(3)
        if not closest or self._columns.direction() == QBoxLayout.Direction.LeftToRight:
            return ""
        return msg.GCARDS_CLOSEST(
            names=", ".join(f"{artist.name} {score:.0f} %" for artist, score in closest)
        )

    def _arrange(self) -> None:
        """The cards beside the board where three fingerprints still fit, else below it."""

        scale = max(1.0, QFontMetricsF(self.font()).height() / 16)
        side = round(_SIDE * scale)
        beside = self.width() >= side + 20 + 3 * (CARD_SIDE * scale + 8)
        across, down = (
            QBoxLayout.Direction.LeftToRight,
            QBoxLayout.Direction.TopToBottom,
        )
        if self._columns.direction() != (across if beside else down):
            self._columns.setDirection(across if beside else down)
            self.arranged.emit()
        both = not beside and self.width() >= 2 * 240 * scale + 20
        if self._cards.direction() != (across if both else down):
            self._cards.setDirection(across if both else down)
        widest = side if beside else 16_777_215
        if self.side.maximumWidth() != widest:
            self.side.setMinimumWidth(side if beside else 0)
            self.side.setMaximumWidth(widest)

    def _refresh(self) -> None:
        chart = self.chart
        figure = chart.figure
        count = len(figure.spokes) if figure is not None else 0
        more = chart.more_artists()
        self.more.setVisible(more > 0)
        self.more.setText(msg.GCARDS_MORE(n=more))
        button = self.sort.button("similarity")
        if button is not None:
            button.setEnabled(count >= 3)
            button.setToolTip("" if count >= 3 else msg.GCARDS_FEW(n=count))
        anchor = chart.anchor
        title = msg.GCARDS_LIKE(artist=anchor.name) if anchor is not None else msg.GCARDS_SIMILAR()
        self.closest_title.setText(title)
        self.closest_title.setAccessibleName(title)
        self.closest.set_rows(
            [
                RowFacts(
                    artist.name,
                    msg.GCARDS_ALBUM() if artist.kind == "album" else "",
                    f"{score:.0f} %",
                    msg.GCARDS_ALIKE(name=artist.name, score=f"{score:.0f}"),
                    share=score / 100,
                    chosen=artist.pick_key,
                )
                for artist, score in chart.closest()
            ]
        )
        self.closest.setVisible(bool(chart.closest()))
        problem = chart.likeness_problem()
        self.closest_note.setText(problem)
        self.closest_note.setVisible(bool(problem))
        self.explanation.setText(msg.GBOARDS_LIKENESS() if count >= 3 else msg.GCARDS_FEW(n=count))


__all__ = [
    "ARTISTS_SHOWN",
    "FingerprintKey",
    "FingerprintPin",
    "FingerprintView",
    "FingerprintsChart",
    "FingerprintsFigure",
    "FingerprintsView",
    "WheelShape",
    "paint_wheel",
    "spoke_length",
    "wheel_shape",
]
