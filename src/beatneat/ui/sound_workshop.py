"""The Sound workshop (0.9.11): one place for everything that changes how songs sound.

A person starts with a goal, reads in one sentence what will happen, and changes the steps below
it. ``SoundWorkshop`` keeps the chain of steps and the head that shows it
(``ui/sound_head.py``), and puts the head on the page that fits the chain: loudness alone in the
files themselves is Audio leveling, a cut alone is Trim, everything else is the songs page
(``ui/sound_steps.py``). The person sees one page: the title, the steps and the chosen songs go
along. Nothing is checked or written here; each page asks for its own.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Final, Protocol, cast

from PySide6.QtCore import QObject, Slot
from PySide6.QtWidgets import QApplication, QInputDialog, QLineEdit, QWidget

from beatneat.automation.audio_trim_find_operations import silence_choices
from beatneat.config import UserSettings
from beatneat.domain.audio_leveling import AacGainChoice, LevelingMethod, LevelingMode
from beatneat.domain.audio_leveling import PhysicalBothMode as Both
from beatneat.domain.sound_chain import (
    CutStep,
    LoudnessStep,
    SaveStep,
    SoundChain,
    SoundPage,
    SoundPlace,
    SoundStep,
    StepKind,
    route,
)
from beatneat.messages import current_catalog, using_catalog
from beatneat.ui import messages_tools_audio as captions
from beatneat.ui import review_messages as labels
from beatneat.ui import sound_calls as calls
from beatneat.ui.closing import window_closing
from beatneat.ui.leveling_workbench import LevelingWorkbench
from beatneat.ui.measuring_page import MeasuringPage, writer
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.sound_editors import PlaceSettings
from beatneat.ui.sound_head import SoundHead
from beatneat.ui.sound_steps import SOUND_WORDS, SoundSteps
from beatneat.ui.sound_trim import SoundTrim
from beatneat.ui.sound_words import STEP_WORDS, Goal, goals
from beatneat.ui.tool_server_service import ToolService
from beatneat.ui.write_confirmation import WriteConfirmationSpec, confirm_write

# The goal that a tool of its own was before: Format conversion, Audio leveling and Trim open the
# workshop with their step chosen.
_GOAL_OF: Final[Mapping[StepKind, str]] = {
    StepKind.SAVE: "format",
    StepKind.LOUDNESS: "even",
    StepKind.CUT: "silence",
}


type WorkshopPage = MeasuringPage | SoundTrim


class SoundLeveling(LevelingWorkbench):
    """Audio leveling inside the workshop: the same page, in the workshop's words."""

    key = "sound_leveling"
    words = SOUND_WORDS

    def count_text(self, tracks: int, total: int) -> str:
        # Fewer: some songs can't be measured, or have loudness tags already.
        whole = tracks == total
        return labels.SOUND_COUNT(n=total) if whole else super().count_text(tracks, total)

    def idle_text(self) -> str:
        return labels.WORKSHOP_EMPTY()

    def measured_text(self, tracks: int) -> str:
        return labels.SOUND_CHECKED(n=tracks)

    def measuring_text(self) -> str:
        return labels.SOUND_CHECKING()


class StepPage(Protocol):
    """What the page of one step gives the workshop, beside being a ``WorkshopPage``."""

    def step(self, old: SoundStep) -> SoundStep: ...

    def show_step(self, step: SoundStep) -> None: ...


def ask_recipe_name(parent: QWidget, suggestion: str) -> str:
    """Ask for the name of a new recipe. "" when the person thinks better of it."""

    name, chosen = QInputDialog.getText(
        parent,
        labels.SOUND_RECIPE_SAVE().rstrip("…"),
        labels.SOUND_RECIPE_NAME(),
        QLineEdit.EchoMode.Normal,
        suggestion,
    )
    return name.strip() if chosen else ""


class SoundWorkshop(QObject):
    """Keeps the steps, and the head that is moved to the page they need."""

    def __init__(
        self,
        parent: QWidget,
        pages: Mapping[SoundPage, Callable[[], WorkshopPage]],
        show: Callable[[WorkshopPage], None],
        service_factory: Callable[[], ToolService],
        *,
        ask_name: Callable[[QWidget, str], str] = ask_recipe_name,
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
    ) -> None:
        """``pages`` build the pages when they are first needed, and ``show`` brings one to the
        front. The page of the songs is always there; without the page of a single step the
        songs page takes its chains."""

        super().__init__(parent)
        self._build = pages
        self._show = show
        self._service_factory = service_factory
        self._ask_name = ask_name
        self._confirm = confirm
        self.pages: dict[SoundPage, WorkshopPage] = {}
        self._places: dict[SoundPage, PlaceSettings] = {}
        self._drafts: dict[SoundPage, tuple[SoundChain, Goal | None]] = {}
        self._opened_at: dict[SoundPage, int] = {}
        self.at = SoundPage.STEPS
        self._settings: UserSettings | None = None
        self._selection: tuple[tuple[Path, ...], int] = ((), 0)
        self._loudness, self._cut = LoudnessStep(), CutStep()
        self._recipes: tuple[calls.Recipe, ...] = ()
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._recipes_read)
        self._runner.failed.connect(self._recipes_failed)
        head = self.head = SoundHead()
        head.goal_chosen.connect(self.start)
        head.goals_wanted.connect(self.show_goals)
        head.changed.connect(self._take)
        head.opened.connect(self._opened)
        head.latest_wanted.connect(lambda: self.steps.open_latest())
        head.recipe_wanted.connect(self._recipe_wanted)

    @property
    def page(self) -> WorkshopPage:
        """The page that is shown."""

        return self._page(self.at)

    @property
    def steps(self) -> SoundSteps:
        return cast("SoundSteps", self._page(SoundPage.STEPS))

    @property
    def chain(self) -> SoundChain:
        return self.head.chain

    # Opening --------------------------------------------------------------------------------------

    def open_selection(
        self,
        paths: Sequence[Path],
        settings: UserSettings,
        *,
        selection_count: int | None = None,
        step: StepKind | None = None,
        marked: bool = False,
        explicit: bool = False,
        switching: bool = False,
        revision: int = 0,
    ) -> None:
        """Open the workshop on Library's selection, with ``step`` chosen for one of the older
        names. What runs, and what is listed for the same songs, stays. ``marked``: opened from
        Tools, where a single song is only the one that Library always marks. An explicit
        list comes from a shortcut for those exact files, even if there is only one."""

        if self._running():
            self._bring(self.at)
            return
        self._settings = settings
        self._selection = (tuple(paths), len(paths) if selection_count is None else selection_count)
        self._loudness, self._cut = _loudness(settings), _cut(settings)
        self.head.set_loudness(self._loudness)
        self._conversion_presets()
        self.head.set_saving(True)
        # An external shortcut names a separate task. Only editing one chain with
        # Add a step should carry songs and the output folder between its pages.
        if step is not None:
            goal = self._goal_of(step)
            kind = self._page_of(goal.chain)
            self._remember()
            chain, saved_goal = self._drafts.get(kind, (goal.chain, goal))
            built = self.pages.get(kind)
            resume = (
                switching
                and not explicit
                and built is not None
                and self._opened_at.get(kind) == revision
                and chain.kinds == (step,)
                and (built.tracks.selected, built.tracks.selected_count) == self._selection
            )
            if chain.kinds != (step,):
                chain, saved_goal = goal.chain, goal
            self.at = kind
            self.head.goal = None
            self.head.show_chain(chain, goal=saved_goal)
            if resume and built is not None:
                built.resume_part(lambda: self._bring(kind))
                return
            if explicit:
                self._opened_at.pop(kind, None)
            else:
                self._opened_at[kind] = revision
        if self.at in self.pages:
            self._open_on(self.page)
        if step is not None:
            # Finish the controls before the first layout and paint of this step.
            self._take(self.chain)
        ask = step is None and not self.chain.steps
        if ask and not self.pages:
            # The first opening: the page comes into view with its goals, and without the parts
            # that wait for one. Qt would measure and style them all in this one turn.
            self._ask_goal()
            ask = False
        self._bring(self.at)
        if (
            not explicit
            and self._selection[1] <= 1
            and (step is StepKind.CUT or (marked and not self.page.has_readings))
        ):
            # Nobody chose that one song, so all songs are offered.
            self.page.tracks.choose("library")
        if ask:
            self.show_goals()
        if not switching:
            # Last: the worker needs Python's lock, and so does everything above.
            self._read_recipes()

    def _remember(self) -> None:
        if self.at in self.pages:
            self._drafts[self.at] = (self.chain, self.head.goal)

    def restore(self, page: object) -> None:
        """History changes the visible head only. Don't reopen files or change a selection."""
        if self.pages.get(self.at) is page or self._running():
            return
        for kind, built in self.pages.items():
            if built is page and kind in self._drafts:
                self._remember()
                self.at = kind
                chain, goal = self._drafts[kind]
                self.head.goal = None
                if chain.steps:
                    self.head.show_chain(chain, goal=goal)
                else:
                    self.head.show_goals(goals(self._loudness, self._cut))
                built.add_scope(self.head)
                self._songs_chosen(built)
                self._follow_stage(built)
                return

    def defaults_changed(self, settings: UserSettings, changed: list[str]) -> None:
        """Adopt defaults still in use. Preserve the scope, custom steps and saved recipes."""
        from beatneat.ui.tool_preferences import CONVERT, LEVEL, TRIM

        if not set(changed).intersection((*TRIM, *LEVEL, *CONVERT)):
            return
        self._settings = settings
        self._conversion_presets()
        for page in self.pages.values():
            if isinstance(page, SoundTrim):
                page.detail.set_listening_seconds(settings.tool_trim_seconds)
                page._lengths = silence_choices(settings)
        if self._running():
            return
        old_cut, old_level = self._cut, self._loudness
        self._loudness, self._cut = _loudness(settings), _cut(settings)
        self.head.set_loudness(self._loudness)
        if set(changed).issubset({"tool_trim_seconds", "loudness_tags_reference_lufs"}):
            return
        if self.head.shows_goals:
            self.head.show_goals(goals(self._loudness, self._cut))
            return
        chain = self.chain
        if not self.head.goal or not self.head.goal.recipe_id:
            if old_cut is not None and chain.find(CutStep) == old_cut:
                chain = chain.adding(self._cut)
            if old_level is not None and chain.find(LoudnessStep) == old_level:
                chain = chain.adding(self._loudness)
        if isinstance(self.page, SoundSteps) and self.page.has_readings:
            self.page.start_over()
        self.head.show_chain(chain)
        self._take(chain)
        if isinstance(self.page, MeasuringPage):
            self.page.settings_changed()

    def open_run(self, run_id: str) -> None:
        """Show the songs of this check."""

        if not self._running():
            self._bring(SoundPage.STEPS)
            self.steps.open_run(run_id)

    def show_goals(self) -> None:
        if self._running():
            return
        if self.page is not self.steps:
            self.steps.tracks.take(self.page.tracks)
        self._bring(SoundPage.STEPS)
        self._ask_goal()

    def _ask_goal(self) -> None:
        self.head.show_goals(goals(self._loudness, self._cut))
        self.steps.show_goals()

    def start(self, goal: Goal) -> None:
        """Begin with the steps of this goal."""

        if self._running():
            return
        if goal.recipe_id and not goal.chain.steps:
            self._delete_recipe(goal)
            return
        # The folder that the person chose before is still the one they want.
        chain, folder = goal.chain, self.chain.folder or self._folder()
        if chain.place in {SoundPlace.MIRROR_TREE, SoundPlace.EXPORT_ONLY} and not chain.folder:
            chain = chain.placed(chain.place, folder, by_album=chain.by_album)
        self.head.goal, self.head.open_step = None, None
        self.head.show_chain(chain, goal=goal)
        self.steps.start_over()
        if goal.key in {"wav", "alac", "mp3"}:
            self.steps.choose_kinds(
                {"wav", "shn"}
                if goal.key == "wav"
                else {"flac", "wav", "shn", "aiff", "ape", "wv", "tta"}
            )
        self._take(chain)
        card = self.head.cards.get(self.head.open_step) if self.head.open_step else None
        (card or self.head.add_button).setFocus()

    def _conversion_presets(self) -> None:
        from beatneat.domain.format_conversion import ConversionTarget, Mp3Preset

        settings = self._settings
        if settings is None:
            return
        built = []
        if settings.lossless_conversion_enabled:
            built.append(
                Goal(
                    "wav",
                    captions.CONVERSION_WAV(),
                    "",
                    SoundChain(
                        steps=(SaveStep(quality=settings.flac_compression_level),),
                        place=SoundPlace.REPLACE
                        if settings.lossless_conversion_replace_originals
                        else SoundPlace.BESIDE,
                    ),
                )
            )
        built.append(
            Goal(
                "alac",
                captions.CONVERSION_ALAC(),
                "",
                SoundChain(
                    steps=(SaveStep(target=ConversionTarget.ALAC),),
                    place=SoundPlace.REPLACE
                    if settings.conversion_location == "replace"
                    else SoundPlace.BESIDE,
                ),
            )
        )
        built.append(
            Goal(
                "mp3",
                captions.CONVERSION_MP3(),
                "",
                SoundChain(
                    steps=(SaveStep(target=ConversionTarget.MP3, mp3_preset=Mp3Preset.V0),),
                    place=SoundPlace.EXPORT_ONLY,
                    by_album=settings.conversion_export_by_album,
                ),
            )
        )
        self.head.conversion_presets(
            [
                *built,
                *(
                    _goal(recipe)
                    for recipe in self._recipes
                    if recipe.chain and StepKind.SAVE in recipe.chain.kinds
                ),
            ]
        )

    def _goal_of(self, step: StepKind) -> Goal:
        ready = goals(self._loudness, self._cut)
        goal = next(goal for goal in ready if goal.key == _GOAL_OF[step])
        if step is not StepKind.LOUDNESS:
            return goal
        # The person's own method, which the goal of the front page leaves alone.
        chain = SoundChain(steps=(self._loudness,), place=SoundPlace.REPLACE)
        return Goal(goal.key, goal.name, goal.note, chain)

    def _folder(self) -> str | None:
        return self.steps.place_settings.folder.text().strip() or None

    # One chain, several pages ---------------------------------------------------------------------

    def _page(self, kind: SoundPage) -> WorkshopPage:
        if (page := self.pages.get(kind)) is not None:
            return page
        page = self.pages[kind] = self._build[kind]()
        page.header.set_title(labels.SOUND_TITLE(), labels.SOUND_DESCRIPTION())
        page.tracks.changed.connect(lambda: self._songs_chosen(page))
        page.stage_changed.connect(lambda _stage: self._follow_stage(page))
        if isinstance(page, SoundSteps):
            page.step_changed.connect(self.head.set_step)
            page.chain_opened.connect(self._chain_opened)
            page.missing_found.connect(self.head.set_missing)
            place = page.place_settings
        else:
            place = PlaceSettings()
            if isinstance(page, SoundTrim):
                page.add_scope(place)
            else:
                column = page.settings_column
                column.insertWidget(column.indexOf(page.latest_button), place)
            if isinstance(page, LevelingWorkbench):
                page.choices_changed.connect(lambda: self._step_chosen(page))
        place.changed.connect(self._placed)
        self._places[kind] = place
        self._open_on(page)
        return page

    def _open_on(self, page: WorkshopPage) -> None:
        if self._settings is not None:
            paths, count = self._selection
            if isinstance(page, SoundTrim):
                page.open_selection(paths, self._settings, selection_count=count)
                page.detail.set_listening_seconds(self._settings.tool_trim_seconds)
            else:
                page.open_selection(paths, self._settings, selection_count=count, defer_count=True)

    def _page_of(self, chain: SoundChain) -> SoundPage:
        if not chain.steps:
            return SoundPage.STEPS
        wanted = route(chain).page
        return wanted if wanted in self._build else SoundPage.STEPS

    def _take(self, chain: SoundChain) -> None:
        """Show this chain on its page. The songs that the person chose go along."""

        old, focus = self.page, QApplication.focusWidget()
        kind = self._page_of(chain)
        page = self._page(kind)
        if page is not old:
            page.tracks.take(old.tracks)
        self._places[kind].show_place(chain)
        if isinstance(page, SoundSteps):
            page.show_chain(chain, self.head.open_step, self._recipe_of(chain))
        elif chain.steps:
            cast("StepPage", page).show_step(chain.steps[0])
        if page is not old:
            self._bring(kind)
            if focus is not None and self.head.isAncestorOf(focus):
                focus.setFocus()

    def _bring(self, kind: SoundPage) -> None:
        """Show this page with the head on it."""

        self.at = kind
        page = self._page(kind)
        if not page.scope.isAncestorOf(self.head):
            page.add_scope(self.head)
        self._songs_chosen(page)
        self._follow_stage(page)
        self._show(page)

    def _songs_chosen(self, page: WorkshopPage) -> None:
        if page is not self.pages.get(self.at):
            return
        try:
            scope = page.tracks.scope()
        except ValueError:  # half a choice, such as an album without its name
            scope = None
        self.head.show_songs(scope, page.tracks.selected_count)

    def _running(self) -> bool:
        page = self.pages.get(self.at)
        return page is not None and page.stage not in {"setup", "review"}

    def _follow_stage(self, page: WorkshopPage) -> None:
        if page is self.pages.get(self.at):
            self.head.set_locked(self._running())

    def _opened(self, kind: StepKind) -> None:
        page = self.page
        if isinstance(page, SoundSteps):
            page.show_step(kind)
        elif isinstance(page, MeasuringPage) and page.has_readings:
            page.change_button.setChecked(True)

    def _placed(self, place: SoundPlace, folder: str | None, by_album: bool) -> None:
        chain = self.chain.placed(place, folder, by_album=by_album)
        self.head.show_chain(chain)
        self._take(chain)

    def _step_chosen(self, page: MeasuringPage) -> None:
        """A page of one step made another choice."""

        if page is self.pages.get(self.at) and self.chain.steps:
            step = cast("StepPage", page).step(self.chain.steps[0])
            self.head.show_chain(self.chain.adding(step))

    def _chain_opened(self, chain: SoundChain) -> None:
        """An earlier check is listed: show its steps."""

        self.head.goal = None
        self.head.show_chain(chain)
        self.steps.show_chain(chain, self.head.open_step, self._recipe_of(chain))

    # Recipes --------------------------------------------------------------------------------------

    def _recipe_of(self, chain: SoundChain) -> str:
        """The recipe that these steps are, unchanged."""

        goal = self.head.goal
        same = goal is not None and goal.recipe_id and goal.chain.steps == chain.steps
        return goal.recipe_id if goal is not None and same else ""

    def _start(self, phase: str, work: Callable[[ToolService], object]) -> None:
        if window_closing(self):
            return
        factory, catalog = self._service_factory, current_catalog()

        def run(_progress: Progress) -> object:
            with using_catalog(catalog):
                return work(factory())

        self._runner.start(phase, run)

    def _read_recipes(self) -> None:
        self._start("read", lambda service: (None, calls.read_recipes(service)))

    def _recipe_wanted(self, what: str) -> None:
        """Save, save over, or delete. The names are asked for, and a deletion too."""

        page, goal = self.page, self.head.goal
        if self._runner.busy or page.write_refused(
            "change the recipes", lambda: self._recipe_wanted(what), "soundRecipe"
        ):
            return
        chain = self.chain
        if what == "delete" and goal is not None:
            self._delete_recipe(goal)
            return
        if what == "update" and goal is not None:
            name, recipe_id = goal.name, goal.recipe_id
        else:
            name, recipe_id = self._ask_name(page, ""), ""
            if not name:
                return
            if any(recipe.name.casefold() == name.casefold() for recipe in self._recipes):
                page.outcome.show_outcome(labels.SOUND_RECIPE_EXISTS(name=name), "danger")
                return

        def save(service: ToolService) -> object:
            saved = calls.save_recipe(writer(service), name, portable_recipe(chain), recipe_id)
            said = labels.SOUND_RECIPE_SAVED(name=saved.name)
            return (saved, said), calls.read_recipes(service)

        self._start("save", save)

    def _delete_recipe(self, goal: Goal) -> None:
        page, name = self.page, goal.name
        if self._runner.busy or page.write_refused(
            "change the recipes", lambda: self._delete_recipe(goal), "soundRecipe"
        ):
            return
        question = WriteConfirmationSpec(
            labels.SOUND_RECIPE_DELETE_ASK(name=name),
            "",
            (),
            (),
            confirm_label=labels.SOUND_RECIPE_DELETE_NOW(),
            kind="change",
        )
        if not self._confirm(page, question):
            return

        def delete(service: ToolService) -> object:
            calls.delete_recipe(writer(service), goal.recipe_id)
            said = labels.SOUND_RECIPE_DELETED(name=name)
            return (None, said), calls.read_recipes(service)

        self._start("delete", delete)

    @Slot(str, object)
    def _recipes_read(self, phase: str, outcome: object) -> None:
        done, recipes = cast(
            "tuple[tuple[calls.Recipe | None, str] | None, tuple[calls.Recipe, ...]]", outcome
        )
        self._recipes = recipes
        self.head.set_recipes([_goal(recipe) for recipe in recipes])
        self._conversion_presets()
        if done is None:
            return
        saved, said = done
        if saved is not None:
            # From here on these steps are the recipe, so that a change can be saved into it.
            self.head.goal = _goal(saved)
            self._conversion_presets()
        elif phase == "delete":
            self.head.goal = None
        if isinstance(self.page, SoundSteps):
            self.page.recipe_id = self._recipe_of(self.chain)
        self.page.outcome.show_outcome(said, "ok")

    @Slot(str, str)
    def _recipes_failed(self, phase: str, message: str) -> None:
        if phase == "read":
            self.head.set_recipes((), labels.SOUND_RECIPES_UNREAD(detail=message))
        else:
            self.page.outcome.show_outcome(labels.SOUND_RECIPE_FAILED(detail=message), "danger")

    def shutdown(self) -> None:
        """The window closes. The pages are the workspace's to close."""

        self._runner.close()


def portable_recipe(chain: SoundChain) -> SoundChain:
    """Conversion presets describe outputs, never a path or a replacement decision."""
    if StepKind.SAVE not in chain.kinds:
        return chain
    return chain.placed(
        SoundPlace.BESIDE if chain.in_place else chain.place, by_album=chain.by_album
    )


def _goal(recipe: calls.Recipe) -> Goal:
    """A saved recipe as a card: its name, and its steps in the order of the work."""

    chain = recipe.chain or SoundChain()
    steps = " · ".join(STEP_WORDS[kind]() for kind in chain.kinds)
    note = steps or labels.SOUND_RECIPE_BROKEN()
    return Goal(f"recipe:{recipe.recipe_id}", recipe.name, note, chain, recipe.recipe_id)


def _cut(settings: UserSettings) -> CutStep:
    """What counts as silence, as the person set it in Settings."""

    own = silence_choices(settings)
    return CutStep(
        least_seconds=own.least_seconds, keep_seconds=own.keep_seconds, level_db=own.level_db
    )


def _loudness(settings: UserSettings) -> LoudnessStep:
    """Same loudness as the person set it in Settings."""

    method, mode = settings.audio_leveling_method, settings.audio_leveling_mode
    both_as_tags = settings.audio_leveling_physical_both == "tags_only"
    if method != "tags" and mode == "both" and both_as_tags:
        # Audio leveling offers no Both here either: it starts with the album.
        mode = "album"
    return LoudnessStep(
        method=LevelingMethod(method),
        mode=LevelingMode(mode),
        target_lufs=settings.audio_leveling_target_lufs,
        missing_only=settings.audio_leveling_missing_only,
        allow_lossy_reencode=settings.audio_leveling_allow_lossy_reencode,
        physical_both=Both(settings.audio_leveling_physical_both),
        aac_gain=AacGainChoice(settings.audio_leveling_aac_gain),
    )


__all__ = ["SoundLeveling", "SoundWorkshop", "StepPage", "ask_recipe_name"]
