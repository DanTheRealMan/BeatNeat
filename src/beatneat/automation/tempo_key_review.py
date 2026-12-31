"""Review the saved BPM and key readings of one measurement (0.9.10).

A measurement keeps what it read: the tempo, the key, how many places of the song agreed, and the
tags the file had. Which tags to write, and what happens to a tag that has a value, only decides
what those readings suggest. ``TempoKeyReview`` sorts them into groups for such a choice without
measuring again, and ``preview_tempo_key`` plans the write of the same suggestions.

Every reading is in exactly one group (:data:`GROUPS`):

* ``suggested``: at least one tag would be written.
* ``tagged``: the chosen tags have values, and the choice keeps them or they say the same.
* ``blank``: a chosen tag is empty and the song gave no clear answer for it.
* ``failed``: the file could not be read, or it changed after it was measured.
"""

from __future__ import annotations

import json
from array import array
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.tempo_key_comparison import (
    key_tag,
    proposed_musical_tags,
    with_usual_tempo,
)
from beatneat.audio.tempo_signal import TempoKeyMeasurement
from beatneat.automation.tempo_key_batch_write import TempoKeyBatchWrite
from beatneat.automation.tempo_key_operations import TempoKeyOperations
from beatneat.db.engine import SessionFactory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.db.tempo_key_batch_repository import measurement_failure_reason
from beatneat.db.tempo_key_readings import SavedReading, TempoKeyReadings
from beatneat.domain.tempo_key_choice import MEASURED_TAGS, TempoKeyBatchPreview, TempoKeyChoice

if TYPE_CHECKING:
    from beatneat.application.mutation_plan import MutationManifest
    from beatneat.automation.service import AutomationService
    from beatneat.config import UserSettings

type TempoKeyGroup = Literal["suggested", "tagged", "blank", "failed"]

GROUPS: Final[tuple[TempoKeyGroup, ...]] = ("suggested", "tagged", "blank", "failed")
# Why a track without a suggestion is where it is, besides the status of its measurement.
CHANGED: Final = "changed"
MEASURE_AGAIN: Final = "measure_again"
_READ: Final = frozenset({"measured", "insufficient_signal"})
_PASS: Final = 5_000


@dataclass(frozen=True, slots=True)
class TempoKeyReading:
    """One measured track under one choice. ``proposed`` holds the tags that would be written."""

    place: int
    path: str
    group: TempoKeyGroup
    status: str
    bpm: float | None = None
    key: str | None = None
    current: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    proposed: Mapping[str, int | str] = field(default_factory=dict)
    # How many places of the song were read, and how many of them agreed. None: an old reading.
    windows: int | None = None
    bpm_agreements: int | None = None
    key_agreements: int | None = None
    # Where those places start, in seconds.
    places: tuple[float, ...] = ()
    # What an earlier method had measured, when this one could not confirm it.
    earlier_bpm: float | None = None
    earlier_key: str | None = None
    # Why there is no suggestion: a code (``status``, CHANGED or MEASURE_AGAIN) and the details.
    reason: str = ""
    detail: str = ""
    note: str = ""
    too_short: bool = False

    @property
    def key_tag(self) -> str | None:
        """The measured key as a tag writes it ("Cm")."""

        return key_tag(self.key)

    @property
    def change_key(self) -> dict[str, object]:
        """What was listed for the track: its tags now and the tags that would be written."""

        return {
            "current": {name: list(values) for name, values in self.current.items()},
            "proposed": dict(self.proposed),
        }


@dataclass(frozen=True, slots=True)
class TempoKeySorted:
    """The places of the readings in each group, and why the failed ones failed (``reason``)."""

    places: Mapping[TempoKeyGroup, array[int]]
    failed: Counter[str]


def chosen_settings(settings: UserSettings, choice: TempoKeyChoice) -> UserSettings:
    """Settings with the policies that ``choice`` gives the two tags."""

    return settings.model_copy(
        update={
            "field_policy_bpm": choice.policy("bpm", settings.field_policy_bpm),
            "field_policy_initial_key": choice.policy(
                "initial_key", settings.field_policy_initial_key
            ),
        }
    )


def _short(document: Mapping[str, Any]) -> bool:
    return (
        document.get("windows_read") == 1 and 0 < float(document.get("analysed_seconds") or 0) < 10
    )


def _suggested(document: Mapping[str, Any], settings: UserSettings) -> dict[str, int | str]:
    """The tags that this reading suggests under the policies of ``settings``."""

    current = (document.get("tag_comparison") or {}).get("current") or {}
    return proposed_musical_tags(
        {name: tuple(values) for name, values in current.items()},
        TempoKeyMeasurement(
            document.get("status", ""),
            document.get("bpm"),
            None if _short(document) else document.get("initial_key"),
            document.get("analysed_seconds") or 0.0,
        ),
        bpm_policy=settings.field_policy_bpm,
        key_policy=settings.field_policy_initial_key,
    )


def _provable(document: Mapping[str, Any]) -> bool:
    """Whether the reading names the exact file it was made from. Only then can it be written."""

    comparison = document.get("tag_comparison") or {}
    identity = comparison.get("source_identity") or {}
    return bool(comparison.get("measurement_revision") or identity.get("sha256_hex"))


class TempoKeyReview:
    """The readings of one measurement, sorted for one choice at a time."""

    def __init__(self, sessions: SessionFactory, run_id: str) -> None:
        self._sessions = sessions
        self._readings = TempoKeyReadings(sessions, run_id)

    def sort(self, choice: TempoKeyChoice) -> TempoKeySorted:
        """Every reading in its group. A whole Library takes a few seconds."""

        settings = self._settings(choice)
        groups: dict[TempoKeyGroup, array[int]] = {group: array("q") for group in GROUPS}
        failed: Counter[str] = Counter()
        after = -1
        while saved := self._readings.after(after, limit=_PASS):
            after = saved[-1].place
            for item in saved:
                pause_for_gui()
                reading = _reading(item, choice, settings)
                groups[reading.group].append(item.place)
                if reading.group == "failed":
                    failed[reading.reason] += 1
        return TempoKeySorted(groups, failed)

    def rows(self, choice: TempoKeyChoice, places: Sequence[int]) -> list[TempoKeyReading]:
        settings = self._settings(choice)
        return [_reading(item, choice, settings) for item in self._readings.at(places)]

    def live(self, choice: TempoKeyChoice, *, offset: int, limit: int) -> list[TempoKeyReading]:
        """What a running measurement has read so far."""

        settings = self._settings(choice)
        found = self._readings.page(offset=offset, limit=limit)
        return [_reading(item, choice, settings) for item in found]

    def _settings(self, choice: TempoKeyChoice) -> UserSettings:
        with self._sessions() as session:
            return chosen_settings(UserSettingsRepository(session).load(), choice)


def _reading(
    saved: SavedReading, choice: TempoKeyChoice, settings: UserSettings
) -> TempoKeyReading:
    document = with_usual_tempo(json.loads(saved.document))
    path, status = str(document.get("path") or ""), str(document.get("status") or "")
    if not saved.current or status == "source_changed":
        return TempoKeyReading(saved.place, path, "failed", status, reason=CHANGED)
    if status not in _READ:
        detail = measurement_failure_reason(
            status,
            document.get("failure_kind"),
            empty=saved.empty,
            scan_failed=saved.scan_failed,
            fingerprint_failure_kind=saved.fingerprint_failure_kind,
        )
        return TempoKeyReading(
            saved.place, path, "failed", status, reason=status, detail=detail or ""
        )
    too_short = _short(document)
    if too_short:
        document = {**document, "initial_key": None, "key_agreements": 0}
    comparison = document.get("tag_comparison") or {}
    current = {name: tuple(values) for name, values in (comparison.get("current") or {}).items()}
    proposed = _suggested(document, settings)
    group: TempoKeyGroup = "suggested"
    reason = ""
    if proposed and not _provable(document):
        group, reason, proposed = "failed", MEASURE_AGAIN, {}
    elif not proposed:
        found = {"bpm": document.get("bpm"), "initial_key": key_tag(document.get("initial_key"))}
        clear = all(
            found[tag] is not None or any(value.strip() for value in current.get(tag, ()))
            for tag in choice.tags
        )
        group, reason = ("tagged", "") if clear else ("blank", status)
    return TempoKeyReading(
        saved.place,
        path,
        group,
        status,
        document.get("bpm"),
        document.get("initial_key"),
        current,
        proposed,
        document.get("windows_read"),
        document.get("bpm_agreements"),
        document.get("key_agreements"),
        tuple(float(place["start_seconds"]) for place in document.get("decoder_windows") or ()),
        document.get("retained_bpm"),
        document.get("retained_initial_key"),
        reason,
        note=str(document.get("decoder_note") or ""),
        too_short=too_short,
    )


class _ChosenTags(TempoKeyOperations):
    """Plan a measured track under the choice of the preview."""

    choice = TempoKeyChoice()

    def preview_measured_track(
        self, path: Path, measurement: Mapping[str, Any], settings: UserSettings
    ) -> tuple[MutationManifest, dict[str, Any]]:
        chosen = chosen_settings(settings, self.choice)
        manifest, payload = super().preview_measured_track(path, measurement, chosen)
        # The write still refuses when these policies are no longer the saved ones.
        return manifest, {**payload, "policies": self._policies(settings)}


class _ChosenWrite(TempoKeyBatchWrite):
    """The batch preview with a choice of tags. Its write is the ordinary batch write."""

    tags: _ChosenTags

    def __init__(self, service: AutomationService, choice: TempoKeyChoice) -> None:
        super().__init__(service)
        self.tags.choice = choice

    @staticmethod
    def _writer(service: AutomationService) -> TempoKeyOperations:
        return _ChosenTags(service)

    def _suggestions(
        self, run_id: str | None, keys: Sequence[str], settings: UserSettings
    ) -> Mapping[str, dict[str, Any]]:
        chosen = chosen_settings(settings, self.tags.choice)
        return {
            key: _with_choice(document, chosen)
            for key, document in super()._suggestions(run_id, keys, settings).items()
        }


def _with_choice(document: dict[str, Any], settings: UserSettings) -> dict[str, Any]:
    comparison = document.get("tag_comparison")
    if not isinstance(comparison, dict):
        return document
    proposed = _suggested(document, settings)
    return {**document, "tag_comparison": {**comparison, "proposed": proposed}}


def preview_tempo_key(
    service: AutomationService,
    request: TempoKeyBatchPreview,
    *,
    progress: Callable[[int, int, str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """``library.tempo_key.batch.preview``: plan exactly these tracks. Without a choice the saved
    suggestions are planned as they were measured."""

    choice = TempoKeyChoice(tags=request.tags, existing=request.existing)
    batch = (
        TempoKeyBatchWrite(service) if choice == TempoKeyChoice() else _ChosenWrite(service, choice)
    )
    return batch.preview(
        request.run_id,
        [Path(path) for path in request.paths],
        progress=progress,
        is_cancelled=is_cancelled,
    )


__all__ = [
    "CHANGED",
    "GROUPS",
    "MEASURED_TAGS",
    "MEASURE_AGAIN",
    "TempoKeyGroup",
    "TempoKeyReading",
    "TempoKeyReview",
    "TempoKeySorted",
    "chosen_settings",
    "preview_tempo_key",
]
