"""The top of the Sound workshop (0.9.11): goals first, then one sentence and the steps.

``SoundHead`` holds the chain of steps. ``show_goals`` offers what a person can want;
``show_chain`` says in one sentence what will happen and lists the steps in the order of the work,
each with its mark. It asks nothing and writes nothing: ``changed`` brings the chain as the person
made it, and the page that shows the songs decides what follows.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QKeySequence, QPaintEvent, QShortcut
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.domain.sound_chain import (
    STEP_ORDER,
    LoudnessStep,
    SoundChain,
    SoundMark,
    SoundStep,
    StepKind,
)
from beatneat.ui import messages_tools_audio as captions
from beatneat.ui import review_messages as labels
from beatneat.ui.action_icons import install_menu_painting, paint_state_glyph
from beatneat.ui.focus_order import one_tab_stop
from beatneat.ui.page_parts import show_with_page
from beatneat.ui.sound_words import (
    FIRST,
    MARK_WORDS,
    STEP_WORDS,
    Goal,
    chain_mark,
    mark_of,
    sentence,
    step_fact,
)
from beatneat.ui.theme_restyle import restyle
from beatneat.ui.tool_shell import bind_enter
from beatneat.ui.widget_paint import widget_painter
from beatneat.ui.wrapping_row import EqualColumnsLayout, WrappingRowLayout

# A step, and a saved recipe, are at most as wide as so many letters.
_CARD_LETTERS: Final = 36
_GOAL_LETTERS: Final = 46
# A filled, a half and an open circle: the marks differ without their colours, too.
_GLYPHS: Final[Mapping[SoundMark, str]] = {
    SoundMark.KEEPS: "dot",
    SoundMark.CHANGES: "half_circle",
    SoundMark.ADDS: "circle",
}


class SoundMarkLabel(QLabel):
    """What was done to the sound: a drawn circle and the words."""

    def __init__(self, mark: SoundMark | None = None) -> None:
        super().__init__()
        self.setObjectName("soundMark")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.mark: SoundMark | None = None
        self.set_mark(mark)

    def set_mark(self, mark: SoundMark | None) -> None:
        self.mark = mark
        show_with_page(self, mark is not None)
        if mark is None:
            return
        name, tip = MARK_WORDS[mark]
        self.setText(name())
        self.setToolTip(tip())
        self.setProperty("mark", mark.value)
        restyle(self)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if self.mark is None:
            return
        with widget_painter(self) as painter:
            side = min(11, self.height() - 4)
            box = QRectF(8, (self.height() - side) / 2, side, side)
            color = self.palette().color(self.foregroundRole())
            paint_state_glyph(painter, _GLYPHS[self.mark], box, color)


class _Card(QPushButton):
    """A button that holds a few labels and is as high as they are."""

    def __init__(self, name: str) -> None:
        super().__init__()
        self.setObjectName(name)
        self.setProperty("actionIcon", "none")
        # As high as the highest card of its line.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(12, 10, 12, 10)
        self.column.setSpacing(4)
        bind_enter(self)

    def add_text(self, name: str, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName(name)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        self.add_label(label)
        return label

    def add_label(self, label: QLabel, alignment: Qt.AlignmentFlag | None = None) -> None:
        # The card is the button: its labels take no click and show the card's own tooltip.
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        if alignment is None:
            self.column.addWidget(label)
        else:
            self.column.addWidget(label, 0, alignment)

    def sizeHint(self) -> QSize:
        return self.column.sizeHint()

    def minimumSizeHint(self) -> QSize:
        return self.column.minimumSize()


class GoalCard(_Card):
    """Something to do with songs, and what that does to the sound."""

    def __init__(self, goal: Goal) -> None:
        super().__init__("soundGoal")
        self.goal = goal
        self.add_text("soundCardName", goal.name)
        self.add_text("soundCardNote", goal.note)
        self.column.addStretch(1)
        mark = chain_mark(goal.chain)
        self.mark = SoundMarkLabel(mark)
        self.add_label(self.mark, Qt.AlignmentFlag.AlignLeft)
        self.setAccessibleName(goal.name)
        said = (goal.note, MARK_WORDS[mark][0]() if mark is not None else "")
        self.setAccessibleDescription(" ".join(filter(None, said)))


class StepCard(_Card):
    """One step of the chain, with its setting and its mark. The open one is checked."""

    def __init__(self, step: SoundStep, mark: SoundMark) -> None:
        super().__init__("soundStep")
        self.kind = StepKind(step.step)
        self.setCheckable(True)
        self.column.setContentsMargins(10, 8, 10, 8)
        self.name = self.add_text("soundCardName", STEP_WORDS[self.kind]())
        self.fact = self.add_text("soundCardNote", "")
        self.column.addStretch(1)
        self.mark = SoundMarkLabel()
        self.add_label(self.mark, Qt.AlignmentFlag.AlignLeft)
        self.show_step(step, mark)

    def show_step(self, step: SoundStep, mark: SoundMark) -> None:
        setting = step_fact(step)
        self.fact.setText(setting)
        self.mark.set_mark(mark)
        self.setAccessibleName(
            labels.SOUND_STEP_SPOKEN(
                name=self.name.text(), setting=setting, mark=MARK_WORDS[mark][0]()
            )
        )
        self.setToolTip(MARK_WORDS[mark][1]())


class _Sentence(QLabel):
    """What will happen, with the choices in bold."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("soundSentence")
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setWordWrap(True)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)


class SoundHead(QWidget):
    """Goals, or the sentence with its steps."""

    # A person chose a goal, wants the goals back, or changed the steps.
    goal_chosen = Signal(object)
    goals_wanted = Signal()
    changed = Signal(object)
    # A person wants to see the settings of this step.
    opened = Signal(object)
    # "Show the last check", below the goals.
    latest_wanted = Signal()
    # "Save as a recipe", "Save into" and "Delete": the workshop asks and does it.
    recipe_wanted = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("soundHead")
        self.chain = SoundChain()
        self.goal: Goal | None = None
        self.open_step: StepKind | None = None
        self._scope: Mapping[str, Any] | None = None
        self._selected = 0
        self._loudness: LoudnessStep | None = None
        self._missing: frozenset[StepKind] = frozenset()
        self._can_save = False
        self._locked = False
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self._build_goals(column)
        self._build_work(column)
        self.work.hide()

    # The goals ----------------------------------------------------------------------------------

    def _build_goals(self, column: QVBoxLayout) -> None:
        self.start = QWidget()
        self.start.setObjectName("soundGoals")
        start = QVBoxLayout(self.start)
        start.setContentsMargins(0, 0, 0, 0)
        start.setSpacing(10)
        title = QLabel(labels.SOUND_GOALS())
        title.setObjectName("soundGoalsTitle")
        start.addWidget(title)
        self._goal_grid = QWidget()
        start.addWidget(self._goal_grid)
        self.recipes_title = QLabel(labels.SOUND_RECIPES())
        self.recipes_title.setObjectName("toolPageHeadline")
        start.addWidget(self.recipes_title)
        self.recipes_problem = QLabel()
        self.recipes_problem.setObjectName("toolPageNote")
        self.recipes_problem.setTextFormat(Qt.TextFormat.PlainText)
        self.recipes_problem.setWordWrap(True)
        start.addWidget(self.recipes_problem)
        self._recipe_grid = QWidget()
        # One or two recipes are as wide as the goals above them, not as the page.
        line = QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(self._recipe_grid, 1)
        line.addStretch(0)
        start.addLayout(line)
        for grid in (self._goal_grid, self._recipe_grid):
            grid.setObjectName("soundGoalGrid")
            EqualColumnsLayout(grid, minimum=260).setSpacing(10)
        self.latest_button = _quiet("soundLatest", labels.SOUND_LATEST())
        self.latest_button.setToolTip(labels.SOUND_LATEST_TIP())
        self.latest_button.clicked.connect(self.latest_wanted)
        start.addWidget(self.latest_button, 0, Qt.AlignmentFlag.AlignLeft)
        # Nothing else is on the page meanwhile: the cards keep to its top.
        start.addStretch(1)
        self.goal_cards: dict[str, GoalCard] = {}
        self.recipe_cards: dict[str, GoalCard] = {}
        column.addWidget(self.start)
        self.set_recipes(())

    def show_goals(self, goals: Sequence[Goal]) -> None:
        """Ask what the person wants. The steps are gone from the page, not from their goal."""

        self.goal_cards = self._fill(self._goal_grid, self.goal_cards, goals)
        self.goal, self.chain, self.open_step = None, SoundChain(), None
        show_with_page(self.start, True)
        self.work.hide()

    def set_recipes(self, recipes: Sequence[Goal], problem: str = "") -> None:
        """``problem``: why the saved recipes can't be shown."""

        self.recipe_cards = self._fill(self._recipe_grid, self.recipe_cards, recipes)
        self.recipes_problem.setText(problem)
        self.recipes_problem.setVisible(bool(problem))
        self.recipes_title.setVisible(bool(recipes or problem))
        self._recipe_grid.setVisible(bool(recipes))
        most = len(recipes) * _GOAL_LETTERS * self.fontMetrics().averageCharWidth()
        self._recipe_grid.setMaximumWidth(max(1, most))

    def _fill(
        self, grid: QWidget, old: Mapping[str, GoalCard], goals: Sequence[Goal]
    ) -> dict[str, GoalCard]:
        if [card.goal for card in old.values()] == list(goals):
            return dict(old)
        _empty(grid, old.values())
        cards = {}
        for goal in goals:
            card = cards[goal.key] = GoalCard(goal)
            card.clicked.connect(lambda _on=False, chosen=goal: self.goal_chosen.emit(chosen))
            _layout(grid).addWidget(card)
            show_with_page(card, True)  # now, not in the next turn: it may get the focus
        return cards

    # The sentence and the steps -------------------------------------------------------------------

    def _build_work(self, column: QVBoxLayout) -> None:
        self.work = QFrame()
        self.work.setObjectName("soundWork")
        work = QVBoxLayout(self.work)
        work.setContentsMargins(14, 12, 14, 12)
        work.setSpacing(10)
        self.sentence_label = _Sentence()
        work.addWidget(self.sentence_label)
        self.preset_label = QLabel(captions.CONVERSION_PRESET())
        self.preset = QComboBox()
        self.preset.setObjectName("soundConversionPreset")
        self.preset.setAccessibleName(self.preset_label.text())
        self.preset_label.setBuddy(self.preset)
        self.preset.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.preset.activated.connect(self._choose_preset)
        self._presets: dict[str, Goal] = {}
        self.preset_note = QLabel(captions.CONVERSION_PRIVATE())
        self.preset_note.setWordWrap(True)
        self.preset_note.setObjectName("toolPageNote")
        for part in (self.preset_label, self.preset, self.preset_note):
            work.addWidget(part)
        row = WrappingRowLayout()
        row.setSpacing(8)
        self.mark = SoundMarkLabel()
        row.addWidget(self.mark)
        row.addStretch()
        self.take_out_button = _quiet("soundTakeOut", labels.SOUND_TAKE_OUT())
        self.take_out_button.clicked.connect(self._take_out)
        self.recipe_button = _quiet("soundRecipe", labels.SOUND_RECIPE())
        self.recipe_button.setProperty("menuButton", True)
        self.recipe_menu = _menu(self.recipe_button)
        self.recipe_menu.aboutToShow.connect(self._fill_recipe_menu)
        self.another_button = _quiet("soundAnother", labels.SOUND_ANOTHER())
        for button in (self.take_out_button, self.recipe_button, self.another_button):
            row.addWidget(button)
        self.another_button.clicked.connect(self.goals_wanted)
        self.strip = QWidget()
        self.strip.setObjectName("soundSteps")
        self.strip.setAccessibleName(labels.SOUND_STEPS())
        EqualColumnsLayout(self.strip, minimum=142).setSpacing(8)
        self.add_button = QPushButton(f"+  {labels.SOUND_ADD()}")
        self.add_button.setObjectName("soundAdd")
        self.add_button.setAccessibleName(labels.SOUND_ADD())
        self.add_button.setToolTip(labels.SOUND_ADD_TIP())
        self.add_button.setProperty("actionIcon", "none")
        self.add_button.setProperty("menuButton", True)
        self.add_button.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.add_menu = _menu(self.add_button)
        self.add_menu.aboutToShow.connect(self._fill_add_menu)
        _layout(self.strip).addWidget(self.add_button)
        # Two or three steps are not stretched over a wide page.
        line = QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(self.strip, 1)
        line.addStretch(0)
        work.addLayout(line)
        work.addLayout(row)
        self.cards: dict[StepKind, StepCard] = {}
        self._group = QButtonGroup(self)
        self._group.buttonToggled.connect(self._card_toggled)
        remove = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.strip)
        remove.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        remove.setAutoRepeat(False)
        remove.activated.connect(self._remove_focused)
        column.addWidget(self.work)

    @property
    def shows_goals(self) -> bool:
        return self.work.isHidden()

    def show_chain(self, chain: SoundChain, *, goal: Goal | None = None) -> None:
        """Show these steps. The open step stays open while it is among them, else the first one
        is. ``goal``: where the person started, such as a saved recipe."""

        self.chain = chain
        self.goal = goal or self.goal
        self.start.hide()
        self.work.show()
        kinds = chain.kinds
        if self.open_step not in kinds:
            self.open_step = kinds[0] if kinds else None
        if tuple(self.cards) != kinds:
            self._replace_cards(chain)
        for step in chain.steps:
            self.cards[StepKind(step.step)].show_step(step, mark_of(step, chain))
        self._check_open()
        self.mark.set_mark(chain_mark(chain))
        self._say()
        self._offer()

    def show_songs(self, scope: Mapping[str, Any] | None, selected: int) -> None:
        """Name the chosen songs in the sentence."""

        if (scope, selected) != (self._scope, self._selected):
            self._scope, self._selected = scope, selected
            if not self.shows_goals:
                self._say()

    def show_open(self, kind: StepKind | None) -> None:
        """Mark this step as the open one, without ``opened``."""

        if kind in self.cards:
            self.open_step = kind
            self._check_open()

    def set_loudness(self, step: LoudnessStep) -> None:
        """What Same loudness starts with when it is added: the saved choices."""

        self._loudness = step

    def set_missing(self, kinds: frozenset[StepKind]) -> None:
        """The steps that this computer can't do. The menu names them, but does not add them."""

        self._missing = kinds

    def set_saving(self, can_save: bool) -> None:
        """Whether recipes can be saved here."""

        self._can_save = can_save
        self._offer()

    def conversion_presets(self, choices: Sequence[Goal]) -> None:
        self._presets = {item.key: item for item in choices}
        self.preset.clear()
        for item in choices:
            self.preset.addItem(item.name, item.key)
        self.preset.addItem(captions.CONVERSION_OWN(), "")
        self._show_preset()

    def _choose_preset(self, index: int) -> None:
        goal = self._presets.get(self.preset.itemData(index))
        if goal is not None:
            self.goal_chosen.emit(goal)
        else:
            self.goal = None
            self.show_open(StepKind.SAVE)
            self.opened.emit(StepKind.SAVE)

    def _show_preset(self) -> None:
        for part in (self.preset_label, self.preset, self.preset_note):
            part.setVisible(StepKind.SAVE in self.chain.kinds)
        goal = self.goal
        choice = goal.key if goal and goal.chain.steps == self.chain.steps else ""
        index = self.preset.findData(choice)
        self.preset.setCurrentIndex(index if index >= 0 else self.preset.findData(""))

    def set_locked(self, locked: bool) -> None:
        """Keep the steps as they are while a step of the page runs."""

        self._locked = locked
        self._offer()

    def _offer(self) -> None:
        for part in (
            *self.cards.values(),
            self.add_button,
            self.take_out_button,
            self.recipe_button,
            self.another_button,
        ):
            part.setEnabled(not self._locked)
        self.preset.setEnabled(not self._locked)
        self._show_preset()
        self.take_out_button.setVisible(bool(self.chain.steps))
        self.recipe_button.setVisible(self._can_save and bool(self.chain.steps))
        more = len(self.chain.steps) < len(STEP_ORDER)
        self.add_button.setVisible(more)
        letter = self.fontMetrics().averageCharWidth()
        self.strip.setMaximumWidth((len(self.chain.steps) + more) * _CARD_LETTERS * letter)

    def _say(self) -> None:
        said = sentence(self.chain, self._scope, selected=self._selected)
        self.sentence_label.setText(said.rich)
        self.sentence_label.setAccessibleName(said.plain)

    def _replace_cards(self, chain: SoundChain) -> None:
        focused = next((kind for kind, card in self.cards.items() if card.hasFocus()), None)
        layout = _layout(self.strip)
        layout.removeWidget(self.add_button)
        for card in self.cards.values():
            self._group.removeButton(card)
        _empty(self.strip, self.cards.values())
        self.cards = {}
        for step in chain.steps:
            card = self.cards[StepKind(step.step)] = StepCard(step, mark_of(step, chain))
            card.clicked.connect(lambda _on=False, kind=card.kind: self._open(kind))
            self._group.addButton(card)
            layout.addWidget(card)
            card.show()  # now, not in the next turn: it may get the focus
        layout.addWidget(self.add_button)
        if focused is not None and self.open_step is not None:
            self.cards[self.open_step].setFocus()

    def _check_open(self) -> None:
        for kind, card in self.cards.items():
            card.setChecked(kind is self.open_step)
        one_tab_stop(self.cards.values())

    def _card_toggled(self, button: QAbstractButton, chosen: bool) -> None:
        """The arrow keys check another card without a click."""

        if chosen and isinstance(button, StepCard) and button.hasFocus():
            self._open(button.kind)

    def _open(self, kind: StepKind) -> None:
        self.open_step = kind
        one_tab_stop(self.cards.values())
        self.opened.emit(kind)

    # Adding and taking out ------------------------------------------------------------------------

    def add_step(self, kind: StepKind) -> None:
        step = FIRST[kind]
        if kind is StepKind.LOUDNESS and self._loudness is not None:
            step = self._loudness
        self.open_step = kind
        self._changed(self.chain.adding(step))

    def remove_step(self, kind: StepKind) -> None:
        """Take a step out. The one after it opens, else the one before."""

        if self._locked or kind not in self.chain.kinds:
            return
        kinds = self.chain.kinds
        at = kinds.index(kind)
        left = kinds[:at] + kinds[at + 1 :]
        if self.open_step is kind:
            self.open_step = left[min(at, len(left) - 1)] if left else None
        self._changed(self.chain.without(kind))

    def _take_out(self) -> None:
        if self.open_step is not None:
            self.remove_step(self.open_step)

    def set_step(self, step: SoundStep) -> None:
        """A person changed a setting of this step."""

        self._changed(self.chain.adding(step))

    def _changed(self, chain: SoundChain) -> None:
        if not self._locked:
            self.show_chain(chain)
            self.changed.emit(chain)

    def _remove_focused(self) -> None:
        for kind, card in self.cards.items():
            if card.hasFocus():
                self.remove_step(kind)
                return

    def _fill_add_menu(self) -> None:
        self.add_menu.clear()
        for kind in STEP_ORDER:
            if kind in self.chain.kinds:
                continue
            name = STEP_WORDS[kind]()
            missing = kind in self._missing
            action = self.add_menu.addAction(
                labels.SOUND_STEP_MISSING(name=name) if missing else name
            )
            action.setEnabled(not missing)
            action.triggered.connect(lambda _on=False, added=kind: self.add_step(added))

    def _fill_recipe_menu(self) -> None:
        self.recipe_menu.clear()
        entries = [(labels.SOUND_RECIPE_SAVE(), "save")]
        if self.goal is not None and self.goal.recipe_id:
            entries += [
                (labels.SOUND_RECIPE_UPDATE(name=self.goal.name), "update"),
                (labels.SOUND_RECIPE_DELETE(name=self.goal.name), "delete"),
            ]
        for text, what in entries:
            action = self.recipe_menu.addAction(text.replace("&", "&&"))
            action.triggered.connect(lambda _on=False, wanted=what: self.recipe_wanted.emit(wanted))


def _quiet(name: str, text: str) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    button.setProperty("actionIcon", "none")
    button.setProperty("kind", "quiet")
    return button


def _menu(button: QPushButton) -> QMenu:
    menu = QMenu(button)
    install_menu_painting(menu)
    button.setMenu(menu)
    return menu


def _layout(grid: QWidget) -> EqualColumnsLayout:
    layout = grid.layout()
    if not isinstance(layout, EqualColumnsLayout):  # both grids and the strip are made with one
        raise TypeError(type(layout).__name__)
    return layout


def _empty(grid: QWidget, cards: Any) -> None:
    for card in cards:
        _layout(grid).removeWidget(card)
        card.hide()
        card.setParent(None)
        card.deleteLater()


__all__ = ["GoalCard", "SoundHead", "SoundMarkLabel", "StepCard"]
