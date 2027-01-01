"""Run the chosen recipe of the Sound workshop on songs that are new in the Library (0.9.11).

The setting "Recipe on new songs" decides: No, Only copies in another folder, or Also in the
Library. While it is on, the program that writes looks every two minutes. It checks the songs that
came since and whose tags are finished, and writes those that are ready: one check and one write
for up to 1,000 songs, each with its place in Activity and its Undo.

What the person decides stays theirs. A check or write that they cancel is not started again for
its songs, and one that they pause waits for their Continue. A copy that they removed is not made
again. A song with added sound never takes the place of its original here, whatever the settings
say.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

from beatneat.application.intake_inbox import is_manual_lane
from beatneat.application.sound_copies import SoundCopies
from beatneat.application.sound_recipes import SoundRecipe, SoundRecipes
from beatneat.automation.audio_leveling_operations import (
    LEVELING_EXECUTE,
    LEVELING_MEASURE,
    AudioLevelingOperations,
)
from beatneat.automation.format_conversion_operations import ConversionScope
from beatneat.automation.leveling_review import preview_leveling
from beatneat.automation.overnight_measure_operations import may_write
from beatneat.automation.scheduled_runs import followed
from beatneat.automation.sound_copies_update import Followers, SoundCopiesUpdate
from beatneat.automation.sound_operations import SOUND_EXECUTE, SoundRequest, SoundWorkshop
from beatneat.automation.sound_writes import SoundWrites
from beatneat.automation.writer_permit import WriterPermit
from beatneat.config import UserSettings
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import AppSettingModel
from beatneat.db.new_song_repository import NewSong, NewSongStore, SongEnd
from beatneat.domain.leveling_preview import LevelingPreview
from beatneat.domain.sound_chain import (
    SoundChain,
    SoundMark,
    SoundPlace,
    SoundWriter,
    route,
    sound_mark,
)
from beatneat.domain.sound_requests import SoundPreviewRequest

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

SCHEDULE_NAME: Final = "sound_new_songs"
POLL_SECONDS: Final = 120.0
FIRST_DELAY_SECONDS: Final = 180.0
SONGS_AT_ONCE: Final = 1_000
_TRY_AGAIN: Final = timedelta(minutes=10)
_STATE_KEY: Final = "sound-new-songs-state"

NO_RECIPE: Final = "Choose a recipe for new songs in Settings."
NO_FOLDER: Final = "Choose the folder for copies of new songs in Settings."
ADDS_SOUND: Final = (
    "This recipe adds sound to a song, so it doesn't run by itself in the Library. Choose copies "
    "in another folder."
)
CUTS_ALONE: Final = (
    "This recipe only cuts silence in the song itself. Do that in Trim audio, where you see each "
    "cut first, or choose copies in another folder."
)
# Whether somebody took the copy of this song (with this recipe) away. None: nobody can say now.
type WasRemoved = Callable[[Path, str], bool | None]


@dataclass(frozen=True, slots=True)
class State:
    """The round that is on its way, with the steps it was started for. ``waits_until``: something
    was in the way, and the next try is then."""

    chain: str | None = None
    check: str | None = None
    write: str | None = None
    waits_until: str | None = None
    problem: str | None = None


def tick(
    service: AutomationService,
    *,
    transport: str = "schedule",
    now: datetime | None = None,
    copies: Followers | None = None,
) -> dict[str, Any]:
    """Look once for new songs and for copies whose original was corrected, and do the next step.
    Only the program that writes does anything."""

    if not may_write(service):
        return {"status": "not_writer"}
    permit = WriterPermit.admit(service)
    if permit is None:
        return {"status": "not_writer"}
    now = now or datetime.now(UTC)
    with service.operation_runs.fenced(permit):
        found = NewSongs(service).look(now, transport)
        said = SoundCopiesUpdate(service, copies).look(
            now, transport=transport, scheduled_by=SCHEDULE_NAME
        )
    return found | {"copies": said}


def status(service: AutomationService) -> dict[str, Any]:
    """What the setting does now, for the pages: since when, and what is in the way."""

    settings, new = service._settings(), NewSongs(service)
    since = new.store.since()
    on = settings.sound_new_songs != "no"
    return {
        "choice": settings.sound_new_songs,
        "since": since.isoformat() if on and since is not None else None,
        "problem": new.problem(settings) or new.load().problem if on else None,
    }


class NewSongs:
    def __init__(self, service: AutomationService, was_removed: WasRemoved | None = None) -> None:
        self.service = service
        self.sessions = service.session_factory
        self.store = NewSongStore(self.sessions)
        self._asked = was_removed

    def look(self, now: datetime, transport: str) -> dict[str, Any]:
        settings, state = self.service._settings(), self.load()
        if settings.sound_new_songs == "no":
            if state != State():
                self.save(State())
            return {"status": "off"}
        since = self.store.since()
        if since is None:
            self.store.start(now)
            return {"status": "started"}
        if state.waits_until is not None and now < datetime.fromisoformat(state.waits_until):
            return {"status": "waits"}
        try:
            return self._step(settings, state, since, now, transport)
        except ValueError as error:
            # A drive that is away, no room, a playlist that needs a decision: said, and tried
            # again later. The songs stay new until then.
            again = (now + _TRY_AGAIN).isoformat()
            self.save(replace(self.load(), waits_until=again, problem=str(error)))
            return {"status": "waits", "problem": str(error)}

    # -- one step -------------------------------------------------------------------------------

    def _step(
        self, settings: UserSettings, state: State, since: datetime, now: datetime, transport: str
    ) -> dict[str, Any]:
        if state.write is not None:
            return self._follow(state, "write", state.write, lambda _run: self._finished(state))
        if state.check is not None:
            return self._follow(
                state,
                "check",
                state.check,
                lambda run: self._write(settings, state, run, transport),
            )
        problem = self.problem(settings)
        if problem is not None:
            raise ValueError(problem)
        recipe, chain = self._recipe(settings), self._chain(settings)
        if recipe is None or chain is None:
            raise ValueError(NO_RECIPE)
        songs = self._next(settings, since, recipe)
        if not songs:
            if state != State():
                self.save(State())
            return {"status": "nothing_new"}
        wanted = SoundRequest(
            scope=ConversionScope.model_validate({"paths": [song.path for song in songs]}),
            chain=chain,
            recipe_id=recipe.recipe_id,
        )
        operation, arguments = SoundWorkshop(self.service).start_check(wanted, None)
        run_id = self._submit(operation, arguments, transport)
        self.save(State(chain.model_dump_json(), run_id))
        return {"status": "checks", "steps": [_said("check", f"{len(songs):,} new songs")]}

    def _follow(
        self,
        state: State,
        kind: Literal["check", "write"],
        run_id: str,
        completed: Callable[[Mapping[str, Any]], dict[str, Any]],
    ) -> dict[str, Any]:
        """Wait for a run, let it go on after its program ended, or take what it did."""

        run = followed(self.service, run_id)
        if run is None:
            self.save(State())
            return {"status": "gone"}
        found, now = str(run.get("status")), str(run.get("run_id"))
        if now != run_id:
            self.save(replace(state, **{kind: now}))
            return {"status": "goes_on", "steps": [_said("continue", kind)]}
        if found == "completed":
            return completed(run)
        if found == "cancelled":
            self._through(state, "left")
            return {"status": "cancelled"}
        if found == "failed":
            error = run.get("error")
            words = error.get("message") if isinstance(error, Mapping) else error
            self._through(state, "written")
            raise ValueError(str(words or "The recipe could not run on new songs."))
        return {"status": "busy"}

    def _write(
        self, settings: UserSettings, state: State, run: Mapping[str, Any], transport: str
    ) -> dict[str, Any]:
        """Write what the check found ready, if the person still wants this recipe."""

        chain, run_id = self._chain(settings), str(run["run_id"])
        if (
            chain is None
            or chain.model_dump_json() != state.chain
            or self.problem(settings) is not None
        ):
            self.save(State())
            return {"status": "changed"}
        if run["operation"] == LEVELING_MEASURE:
            operation = LEVELING_EXECUTE
            answer = preview_leveling(
                AudioLevelingOperations(self.service), LevelingPreview(measurement_run_id=run_id)
            )
        else:
            operation = SOUND_EXECUTE
            answer = SoundWrites(self.service).preview(SoundPreviewRequest(check_run_id=run_id))
        confirmation = answer.get("confirmation_id")
        if confirmation is None or answer.get("ready_count") == 0:
            self._through(state, "done")
            return {"status": "nothing_to_write"}
        write = self._submit(operation, {"confirmation_id": confirmation}, transport)
        self.save(replace(state, write=write, waits_until=None, problem=None))
        return {"status": "writes", "steps": [_said("write", "new songs")]}

    def _finished(self, state: State) -> dict[str, Any]:
        self._through(state, "done")
        return {"status": "written"}

    def _through(self, state: State, end: Literal["done", "left", "written"]) -> None:
        """Remember that these songs had their turn, and end the round. ``written``: only the ones
        that were written had it, the others come again."""

        run_id = state.check
        ends: dict[str, SongEnd] = {}
        if run_id is not None and (end != "written" or state.write is not None):
            run = self.service.get_operation_run(run_id, items_limit=0)
            if end != "written":
                ends = {normalize_path(path): end for path in self._scope(run).paths or ()}
            if run["operation"] != LEVELING_MEASURE and end != "left":
                for song in SoundWorkshop(self.service)._list(run_id):
                    if song.status == "held":
                        ends[song.key] = "held"
                    elif song.status == "unneeded":
                        ends[song.key] = "done"
        self.store.through(ends, run_id)
        self.save(State())

    # -- the songs ------------------------------------------------------------------------------

    def was_removed(self, original: Path, recipe: str) -> bool | None:
        """What the journals and the drives say of an earlier copy. They are read when the first
        new song comes, and once for each look."""

        if self._asked is None:
            self._asked = SoundCopies(self.sessions).was_removed
        return self._asked(original, recipe)

    def _next(self, settings: UserSettings, since: datetime, recipe: SoundRecipe) -> list[NewSong]:
        """The next new songs, with the ones beside them that waited for the rest of an album."""

        found, old = self.store.fresh(since, SONGS_AT_ONCE)
        ends: dict[str, SongEnd] = {song.key: "not_new" for song in old}
        songs: list[NewSong] = []
        for song in found:
            if is_manual_lane(song.path.parent, settings.intake_folders):
                continue
            removed = self.was_removed(song.path, recipe.recipe_id)
            if removed:
                ends[song.key] = "removed"
            elif removed is False:
                songs.append(song)
        if ends:
            self.store.through(ends)
        beside = self.store.waiting_beside(songs) if songs else []
        return sorted({song.key: song for song in (*songs, *beside)}.values())

    # -- the recipe -----------------------------------------------------------------------------

    def problem(self, settings: UserSettings) -> str | None:
        """Why the recipe can't run by itself, as a sentence. None: it can."""

        recipe = self._recipe(settings)
        if recipe is None:
            return NO_RECIPE
        if settings.sound_new_songs == "copies" and not settings.sound_new_songs_folder.strip():
            return NO_FOLDER
        chain = self._chain(settings)
        if chain is None:
            return recipe.problem or NO_RECIPE
        if not chain.steps or not chain.in_place:
            return None
        if sound_mark(chain) is SoundMark.ADDS:
            return ADDS_SOUND
        return CUTS_ALONE if route(chain).writer is SoundWriter.TRIM else None

    def _recipe(self, settings: UserSettings) -> SoundRecipe | None:
        if not settings.sound_new_songs_recipe:
            return None
        with self.sessions() as session:
            return SoundRecipes(session).find(settings.sound_new_songs_recipe)

    def _chain(self, settings: UserSettings) -> SoundChain | None:
        """The steps of the recipe. Copies go into folders by artist and album, because songs of
        different albums can have the same name."""

        recipe = self._recipe(settings)
        if recipe is None or recipe.chain is None or settings.sound_new_songs != "copies":
            return None if recipe is None else recipe.chain
        folder = settings.sound_new_songs_folder.strip()
        return recipe.chain.placed(SoundPlace.EXPORT_ONLY, folder, by_album=True)

    # -- kept -----------------------------------------------------------------------------------

    @staticmethod
    def _scope(run: Mapping[str, Any]) -> ConversionScope:
        return ConversionScope.model_validate(run["arguments"]["request"]["scope"])

    def _submit(self, operation: str, arguments: dict[str, Any], transport: str) -> str:
        run = self.service.submit_operation_run(
            operation, arguments, transport=transport, scheduled_by=SCHEDULE_NAME
        )
        return str(run["run_id"])

    def load(self) -> State:
        with self.sessions() as session:
            row = session.get(AppSettingModel, _STATE_KEY)
        try:
            return State() if row is None else State(**json.loads(row.value))
        except (TypeError, ValueError):
            return State()

    def save(self, state: State) -> None:
        with self.sessions.begin() as session:
            row = session.get(AppSettingModel, _STATE_KEY)
            if row is None:
                row = AppSettingModel(key=_STATE_KEY)
                session.add(row)
            row.value, row.updated_at = json.dumps(asdict(state)), datetime.now(UTC)


def _said(action: str, kind: str) -> dict[str, str]:
    return {"action": action, "kind": kind}


def start_monitor(
    service: Callable[[], AutomationService],
    *,
    transport: str,
    paused: Callable[[], bool],
    report: Callable[[str], None] | None = None,
    first_delay_seconds: float = FIRST_DELAY_SECONDS,
) -> Any:
    """Look every two minutes on a thread of its own, while this program writes."""

    from beatneat.automation.overnight_measure_operations import OvernightMeasureMonitor

    monitor = OvernightMeasureMonitor(
        tick=lambda: tick(service(), transport=transport),
        paused=paused,
        poll_seconds=POLL_SECONDS,
        first_delay_seconds=first_delay_seconds,
        report=report,
        thread_name="beatneat-sound-new-songs",
        label="recipe on new songs",
    )
    monitor.start()
    return monitor


__all__ = [
    "ADDS_SOUND",
    "CUTS_ALONE",
    "NO_FOLDER",
    "NO_RECIPE",
    "SCHEDULE_NAME",
    "NewSongs",
    "State",
    "WasRemoved",
    "start_monitor",
    "status",
    "tick",
]
