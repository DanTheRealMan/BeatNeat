"""The recovery room of an Apply that converts MPEG Layer II first (0.8.63, T1006 finding 2).

"Convert it first, then apply" (``approved_layer_ii_handling``) leaves more in the recovery
folder than the tag write's backup of the file as it was:

* the conversion keeps the Layer II original in recovery;
* the rebuilt tag write backs up the converted file, which is larger (Layer III at the chosen bit
  rate, usually higher than the source's);
* a write refused after the conversion puts the conversion back, which parks the converted file in
  recovery as well.

Before, the Apply's check reserved only the original's size for the tag backup and the conversion
reserved its original separately, so the two together could pass the byte ceiling (Codex's probe:
727,574 bytes kept under a 484,916-byte ceiling). Now:

* **Before the conversion** the Apply's check reserves the projected peak (:func:`need`): the tag
  backups with the converted size estimated from the bit rates (:func:`estimated_converted_bytes`,
  rounded up), the originals and the put-back copies, each a part of the Apply's reservation
  (``application/recovery_reservation``). The conversion step then reserves nothing more
  (``automation/apply_repairs._run_step``).
* **After the conversion** the rebuilt write is checked again with the real sizes
  (:func:`reassess_after_conversion`): its tag backups and the put-back copy. When it would pass a
  limit the conversion is put back and the Apply is refused, nothing written.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from beatneat.application.recovery_reservation import CONVERSION, COVER, ROLLBACK, TAG

if TYPE_CHECKING:
    from beatneat.application.recovery_capacity import RecoveryCapacityAssessment
    from beatneat.application.recovery_reservation import ApplyReservation
    from beatneat.automation.apply_repairs import DamagePlan, DoneRepair

# The most a Layer III frame holds (kbps): an upper bound for a VBR conversion's size.
_LAYER3_MAX_KBPS: Final = 320
# Room for what the converted file adds besides its audio (the encoder's header frame, frame
# padding, tags written again).
_CONVERSION_MARGIN_BYTES: Final = 64 * 1024


@dataclass(frozen=True, slots=True)
class ConvertFirstNeed:
    """The room an Apply's conversions need beyond its confirmed tag backups."""

    converted_files: int = 0
    original_bytes: int = 0
    estimated_bytes: int = 0
    cover_sizes: tuple[int, ...] = ()

    @property
    def extra_files(self) -> int:
        """The originals kept and the put-back copies (the tag backups are counted already)."""

        return 2 * self.converted_files

    @property
    def extra_bytes(self) -> int:
        """The larger tag backups, the originals kept and the put-back copies."""

        # (estimated - original) more for the tag backups, the originals, the put-back copies.
        return 2 * self.estimated_bytes

    def planned(self, backup_count: int, backup_bytes: int) -> tuple[int, int]:
        """``(files, bytes)`` the Apply's check reserves for these tag backups."""

        return (
            backup_count + self.extra_files + len(self.cover_sizes),
            backup_bytes + self.extra_bytes + sum(self.cover_sizes),
        )

    def parts(self, backup_count: int, backup_bytes: int) -> dict[str, tuple[int, int]]:
        """The same room as the Apply's reservation's parts."""

        return {
            TAG: (backup_count, backup_bytes + self.estimated_bytes - self.original_bytes),
            CONVERSION: (self.converted_files, self.original_bytes),
            ROLLBACK: (self.converted_files, self.estimated_bytes),
            **({COVER: (len(self.cover_sizes), sum(self.cover_sizes))} if self.cover_sizes else {}),
        }


NO_NEED: Final = ConvertFirstNeed()


def estimated_converted_bytes(size_bytes: int, plan: Mapping[str, Any]) -> int:
    """A converted file's size, rounded up: the original's size scaled by the target bit rate
    over the source's (the most a Layer III frame holds for a VBR target), never less than the
    original, plus a margin."""

    source = plan.get("source_kbps")
    target = plan.get("target_kbps") if plan.get("target_mode") == "cbr" else _LAYER3_MAX_KBPS
    if not isinstance(source, int) or source <= 0 or not isinstance(target, int):
        ratio = _LAYER3_MAX_KBPS / 32  # no rates to go by: the largest a Layer III file can be
    else:
        ratio = max(1.0, target / source)
    return math.ceil(size_bytes * ratio) + _CONVERSION_MARGIN_BYTES


def need(plans: Iterable[DamagePlan | None]) -> ConvertFirstNeed:
    """The room the conversions of ``plans`` need (on a worker: it reads each file's size)."""

    files = 0
    original = 0
    estimated = 0
    for plan in plans:
        if plan is None:
            continue
        for step in plan.steps:
            if step.kind != "mp2_conversion":
                continue
            try:
                size = plan.path.stat().st_size
            except OSError:
                continue  # the conversion's own checks refuse a file that cannot be read
            files += 1
            original += size
            estimated += estimated_converted_bytes(size, step.plan)
    if not files:
        return NO_NEED
    return ConvertFirstNeed(files, original, estimated)


def converted_paths(repairs: Iterable[DoneRepair]) -> tuple[Path, ...]:
    """The files the repairs converted (a conversion never renames them)."""

    return tuple(repair.path for repair in repairs if repair.kind == "mp2_conversion")


def reassess_after_conversion(
    reservation: ApplyReservation,
    root: Path,
    assess: Callable[..., RecoveryCapacityAssessment],
    *,
    backup_count: int,
    backup_bytes: int,
    converted: Iterable[Path],
) -> RecoveryCapacityAssessment | None:
    """Check the rebuilt write again with the real sizes, before its tags are written: its tag
    backups (``backup_count`` and ``backup_bytes``, at the converted size) and the copy each
    conversion would park if it were put back. Returns the refusing assessment (the caller puts
    the conversions back: their put-back copies are counted then), or None when the write fits.
    ``assess(planned_file_count=, planned_bytes=, on_reserved=)`` is the caller's check of
    ``root``.

    0.8.64: with no conversion left (each one refused and put back), the rebuilt write's own tag
    backups replace the room held for the confirmed ones (a refused member's, the conversions'
    growth) and no converted file can be parked: nothing more is held for them."""

    paths = tuple(converted)
    if not paths:
        reservation.release_held(TAG)
        reservation.release_held(ROLLBACK)
        if backup_count or backup_bytes:
            reservation.hold_unchecked(root, TAG, backup_count, backup_bytes)
        return None
    sizes = 0
    for path in paths:
        sizes += path.stat().st_size
    reservation.release_held(TAG)
    reservation.release_held(ROLLBACK)
    parts = {TAG: (backup_count, backup_bytes), ROLLBACK: (len(paths), sizes)}
    assessment = assess(
        planned_file_count=backup_count + len(paths),
        planned_bytes=backup_bytes + sizes,
        on_reserved=reservation.splitter(root, parts),
    )
    if assessment.allowed:
        return None
    # The conversions are put back: the converted files go to recovery whatever the limit says.
    reservation.hold_unchecked(root, ROLLBACK, len(paths), sizes)
    return assessment


def refusal_words(assessment: RecoveryCapacityAssessment) -> str:
    """Why the rebuilt write was refused, in the Apply's words."""

    return (
        "After the conversion, the write's backup and the room to put the conversion back would "
        "pass the recovery limit: " + assessment.message
    )


__all__ = [
    "NO_NEED",
    "ConvertFirstNeed",
    "converted_paths",
    "estimated_converted_bytes",
    "need",
    "reassess_after_conversion",
    "refusal_words",
]
