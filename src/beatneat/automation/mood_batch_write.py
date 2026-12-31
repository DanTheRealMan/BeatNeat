"""Write mood tags to many measured songs with one confirmation.

The same steps as BPM and key (``tempo_key_batch_write.py``): a preview binds every suggestion to
its exact source file, the confirmation works once and lasts 20 minutes, and a stopped write goes
on without writing a song twice. A song that already has a mood tag is left out. Each song keeps
its own receipt and backup, and the whole write is one run with one Undo
(``tag_batch_writes.py``).

0.9.10: a preview without a run takes the current saved reading of each song, whichever
measurement made it. Writing a saved suggestion measures nothing, so it needs no add-on.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from beatneat.application.mutation_plan import MutationManifest
from beatneat.automation.mood_operations import MoodOperations, mood_model_folder, mood_profile
from beatneat.automation.tag_batch_writes import MOOD
from beatneat.automation.tempo_key_batch_write import TempoKeyBatchWrite
from beatneat.automation.tempo_key_operations import TempoKeyOperations
from beatneat.db.mood_readings import saved_moods
from beatneat.db.operation_run_repository import OperationRunRepository, RunRow
from beatneat.db.tempo_key_batch_repository import MOOD_BATCH_MEASURE

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.config import UserSettings

MOOD_BATCH_PREVIEW: Final = "library.mood.batch.preview"
MOOD_BATCH_EXECUTE: Final = MOOD.execute
MOOD_BATCH_UNDO: Final = MOOD.undo

_OTHER_MODEL: Final = "The mood model changed after this measurement. Measure again."
_NOT_THERE: Final = "This song is no longer at this place. It was moved, renamed or deleted."
_NO_SUGGESTION: Final[Mapping[str, str]] = {
    "existing_mood": "This song already has a mood tag.",
    "abstained": "The measurement was not sure enough to suggest a mood.",
    "other_model": _OTHER_MODEL,
}


class MeasuredMoodTags(MoodOperations):
    """Prepare a mood tag from a stored measurement without measuring the song again."""

    @staticmethod
    def _policies(settings: UserSettings) -> list[str]:
        return [str(mood_model_folder(settings)), settings.ffmpeg_executable, mood_profile().name]

    def preview_measured_track(
        self, path: Path, measurement: Mapping[str, Any], settings: UserSettings
    ) -> tuple[MutationManifest, dict[str, Any]]:
        comparison = measurement.get("tag_comparison") or {}
        digest = (comparison.get("source_identity") or {}).get("sha256_hex")
        status = str(measurement.get("status"))
        if (
            status != "measured"
            or not (comparison.get("proposed") or {}).get("mood")
            or not isinstance(digest, str)
        ):
            raise ValueError(_NO_SUGGESTION.get(status, "This song has no measured mood."))
        record, root, backup, source = self._preview_source(path, settings, digest)
        # A suggestion only ever fills an empty mood tag.
        if self._current_tags(record.path) != comparison.get("current"):
            raise ValueError(_NO_SUGGESTION["existing_mood"])
        return self._preview_payload(record, root, backup, source, comparison, settings)


class MoodBatchWrite(TempoKeyBatchWrite):
    """Preview, write and undo mood tags for songs with a saved mood reading."""

    _batch = MOOD
    _operation = MOOD.execute
    _plans = MOOD.plans
    _label = "mood"

    @staticmethod
    def _writer(service: AutomationService) -> TempoKeyOperations:
        return MeasuredMoodTags(service)

    def _require_measurement(self, run_id: str | None, settings: UserSettings) -> None:
        if run_id is None:
            return  # each saved reading names the model that made it (``_suggestions``)
        run = self._run(run_id)
        if run is None or run.operation != MOOD_BATCH_MEASURE:
            raise ValueError("Choose a mood measurement run.")
        saved = run.arguments.get("_mood_settings")
        if (
            not isinstance(saved, Mapping)
            or saved.get("profile") != mood_profile().name
            or saved.get("model") != str(mood_model_folder(settings))
        ):
            raise ValueError(_OTHER_MODEL)

    def _suggestions(
        self, run_id: str | None, keys: Sequence[str], settings: UserSettings
    ) -> Mapping[str, dict[str, Any]]:
        if run_id is not None:
            return super()._suggestions(run_id, keys, settings)
        with self.sessions() as session:
            saved = saved_moods(session, keys)
        profile = mood_profile().name
        return {
            key: {
                "path": reading.path,
                "status": (
                    "other_model"
                    if reading.profile != profile
                    else "abstained"
                    if reading.mood is None
                    else "measured"
                ),
                "tag_comparison": {
                    "current": {},
                    "proposed": {"mood": reading.mood} if reading.mood else {},
                    "source_identity": {"sha256_hex": reading.sha256},
                },
            }
            for key, reading in saved.items()
        }

    def _unmeasured(self, run_id: str | None, path: Path) -> str:
        if _gone(path):
            return _NOT_THERE
        if run_id is None:
            return "This song has no saved mood reading."
        return super()._unmeasured(run_id, path)

    def _refused(self, path: Path, error: Exception) -> str:
        return _NOT_THERE if _gone(path) else super()._refused(path, error)

    def _suggestion(self, raw: str) -> dict[str, Any]:
        return dict(json.loads(raw))

    def _run(self, run_id: str) -> RunRow | None:
        with self.sessions() as session:
            return OperationRunRepository(session.connection()).get(run_id)


def _gone(path: Path) -> bool:
    """Whether its folder answers and the file is not in it. A drive that is away says nothing."""

    try:
        return path.parent.is_dir() and not path.exists()
    except OSError:
        return False


__all__ = [
    "MOOD_BATCH_EXECUTE",
    "MOOD_BATCH_PREVIEW",
    "MOOD_BATCH_UNDO",
    "MoodBatchWrite",
]
