"""One Apply's room in the recovery folder, from its first check to its write (0.8.63).

T1005 finding 8 gave each desktop Review Apply one owner for its capacity reservation
(:class:`ApplyReservation`). T1006 finding 2 found that an Apply which converts MPEG Layer II first
(``approved_layer_ii_handling`` convert first) needs more room than its tag backups: the converted
file's original stays in recovery, the rebuilt tag write backs up the larger converted file, and a
write refused after the conversion puts the conversion back, which parks the converted file in
recovery too. The owner now holds those as separate parts:

* :data:`TAG`: the tag write's backups;
* :data:`CONVERSION`: the originals the conversions keep in recovery;
* :data:`ROLLBACK`: the converted files a put-back conversion parks there.
* :data:`PARKED` (0.8.64, T1010b): the copies a put-back actually parked there (a repaired or
  converted file, a leftover staged copy), counted as they are made. They stay counted whatever
  becomes of the write: a Bulk Apply's later reassessment gives back the room it held in advance
  (``ROLLBACK``), never this.

Each part is given back or kept on its own, against what the Apply actually left in the folder
(:meth:`ApplyReservation.after_write_succeeded`, :meth:`ApplyReservation.after_write_failed`). The
desktop (``ui/recovery_recheck``) and the automation service (``AutomationService
.execute_review_apply`` and its Bulk Apply) share it. Any thread may call it.
"""

from __future__ import annotations

import functools
import threading
from collections.abc import Callable, Collection, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self

from beatneat.application.backup_policy import requires_review_backup
from beatneat.application.recovery_capacity import (
    release_recovery_reservation,
    reserve_recovery_space,
    split_recovery_reservation,
)

if TYPE_CHECKING:
    from beatneat.application.mutation_plan import MutationManifest

TAG: Final = "tag"
COVER: Final = "cover"
CONVERSION: Final = "conversion"
ROLLBACK: Final = "rollback"
PARKED: Final = "parked"


class ApplyReservation:
    """The capacity reservation of one Apply, from the check before its confirmation to its
    write, with one owner (see the module).

    Every allowed check of the Apply holds its reservation here (:meth:`holder`, or
    :meth:`splitter` for one check whose room is split into parts). The Apply then ends it:

    * :meth:`give_back` when no copy was kept: the confirmation declined, the checks failed,
      stopped or were cancelled, the write could not start, the re-check refused or was
      cancelled;
    * :meth:`after_write_succeeded`: the tag backups stay counted while they stay in the folder
      (Backup strategy keeps full files), the conversions' originals stay (0.8.64: when a
      conversion began), and no put-back copy was made;
    * :meth:`after_write_failed`: the tag backups stay counted once the write began backing up;
      a conversion that started keeps its original's room, and one that finished and was put back
      keeps the room of the copy it parked (0.8.64: the copies counted as ``PARKED`` when the
      put-back made them, else the room held for them in advance).

    A check that reserves after the Apply ended (one left behind by a Cancel) gives its
    reservation back at once; Continue after a Pause opens it again (:meth:`reopen`)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._held: list[tuple[str, Path, int]] = []
        # 0.8.64: the (files, bytes) of each part a split check held, by its order, so one
        # item's share of a part can be given back (:meth:`release_share`).
        self._sizes: dict[int, tuple[int, int]] = {}
        self._ended = False
        self.handed_to_write = False
        # The tag write began (its backups from here on); a conversion began; one finished.
        self.writing = False
        self.converting = False
        self.converted = False

    def reopen(self) -> None:
        """The Apply's checks run again (Continue after a Pause): it holds again."""

        with self._lock:
            self._ended = False
            self.handed_to_write = False
            self.writing = False
            self.converting = False
            self.converted = False

    def holder(self, root: Path, part: str = TAG) -> Callable[[int], None]:
        """``on_reserved`` for a check of ``root`` (as the check spells it), held as ``part``."""

        def hold(order: int) -> None:
            self._hold(part, root, order)

        return hold

    def splitter(self, root: Path, parts: Mapping[str, tuple[int, int]]) -> Callable[[int], None]:
        """``on_reserved`` for one check of ``root`` whose room is ``parts`` (``{part: (files,
        bytes)}``, summing to what the check reserved): the reservation is split so each part is
        given back or kept on its own. One part: held as it is."""

        wanted = [(name, files, size) for name, (files, size) in parts.items() if files or size]

        def hold(order: int) -> None:
            if len(wanted) <= 1:
                if wanted:
                    self._sized(order, wanted[0][1], wanted[0][2])
                self._hold(wanted[0][0] if wanted else TAG, root, order)
                return
            orders = split_recovery_reservation(
                root, order, [(files, size) for _name, files, size in wanted]
            )
            if not orders:  # already gone (a walk carried nothing of it)
                return
            for (name, files, size), part_order in zip(wanted, orders, strict=True):
                self._sized(part_order, files, size)
                self._hold(name, root, part_order)

        return hold

    def _sized(self, order: int, file_count: int, byte_count: int) -> None:
        with self._lock:
            self._sizes[order] = (file_count, byte_count)

    def release_share(self, part: str, file_count: int, byte_count: int) -> None:
        """0.8.64: give back one item's share of ``part`` (a conversion refused before it ran:
        its original never reached recovery) and keep the rest held. A part held without its
        size (or already given back) is left as it is."""

        with self._lock:
            place = next(
                (
                    index
                    for index, (name, _root, order) in enumerate(self._held)
                    if name == part and order in self._sizes
                ),
                None,
            )
            if place is None:
                return
            name, root, order = self._held[place]
            files, size = self._sizes[order]
            rest = (max(0, files - file_count), max(0, size - byte_count))
            if rest == (0, 0):
                del self._held[place]
                del self._sizes[order]
                whole: int | None = order
            else:
                whole = None
        if whole is not None:
            release_recovery_reservation(root, whole)
            return
        orders = split_recovery_reservation(root, order, [rest, (files - rest[0], size - rest[1])])
        with self._lock:
            self._sizes.pop(order, None)
            if not orders:  # already gone (a walk carried nothing of it)
                self._held = [entry for entry in self._held if entry[2] != order]
                return
            self._sizes[orders[0]] = rest
            self._held = [
                (name, root, orders[0]) if entry[2] == order else entry for entry in self._held
            ]
        release_recovery_reservation(root, orders[1])

    def hold_unchecked(self, root: Path, part: str, file_count: int, byte_count: int) -> None:
        """Count copies that are about to be made whatever the limits say (a conversion put
        back parks the converted file in recovery) as ``part``."""

        order = reserve_recovery_space(root, file_count, byte_count)
        if order is not None:
            self._hold(part, root, order)

    def _hold(self, part: str, root: Path, order: int) -> None:
        with self._lock:
            if not self._ended:
                self._held.append((part, root, order))
                return
        release_recovery_reservation(root, order)

    def release_held(self, part: str | None = None) -> None:
        """Give back what is held (of ``part``, or all) and stay open."""

        with self._lock:
            released = [entry for entry in self._held if part is None or entry[0] == part]
            self._held = [entry for entry in self._held if entry not in released]
        for _part, root, order in released:
            release_recovery_reservation(root, order)

    def give_back(self, part: str | None = None) -> None:
        """Give back ``part`` (it left nothing in the folder); without a part, end the
        reservation and give back everything (no copy was kept)."""

        if part is None:
            with self._lock:
                self._ended = True
        self.release_held(part)

    def keep(self, part: str | None = None) -> None:
        """Keep ``part`` counted (its copies stay in the folder until the next count includes
        them); without a part, end the reservation keeping everything."""

        with self._lock:
            if part is None:
                self._ended = True
                self._held = []
            else:
                self._held = [entry for entry in self._held if entry[0] != part]

    def after_write_succeeded(
        self,
        *,
        retained: bool,
        manifests: tuple[MutationManifest, ...] = (),
        cover_paths: Collection[Path] = (),
    ) -> None:
        """The write committed: its backups stay counted only while they stay (``retained``);
        the conversions' originals stay; no conversion was put back."""

        self.give_back(COVER)  # Artwork checks and reserves the actual tagged sizes.
        if not retained and manifests:
            temporary = [m for m in manifests if not requires_review_backup(m, cover_paths)]
            if len(temporary) < len(manifests):
                # A mixed batch keeps the room for exactly the originals it retains.
                # Unsized reservations stay conservatively counted until the next walk.
                if temporary:
                    self.release_share(
                        TAG,
                        sum(m.backup_count for m in temporary),
                        sum(m.backup_bytes for m in temporary),
                    )
                retained = True
        if retained:
            self.keep(TAG)
        else:
            self.give_back(TAG)
        # 0.8.64: only a conversion that began keeps its original's room (one refused before it
        # ran left nothing).
        if self.converting:
            self.keep(CONVERSION)
        else:
            self.give_back(CONVERSION)
        self.give_back(ROLLBACK)
        self.keep(PARKED)  # 0.8.64: copies a refused member's put-back left there
        self.keep()

    def after_write_failed(self) -> None:
        """The write stopped: what it left stays counted (see the class)."""

        self.give_back(COVER)
        if self.writing:
            self.keep(TAG)
        else:
            self.give_back(TAG)
        if self.converting:
            self.keep(CONVERSION)
        else:
            self.give_back(CONVERSION)
        # 0.8.64 (T1010b): the copies a put-back parked are counted as themselves (PARKED); the
        # room held for them in advance stays only when none was counted.
        if self.converted and not self.held(PARKED):
            self.keep(ROLLBACK)
        else:
            self.give_back(ROLLBACK)
        self.keep(PARKED)
        self.keep()

    @property
    def ended(self) -> bool:
        return self._ended

    def held(self, part: str | None = None) -> tuple[tuple[Path, int], ...]:
        with self._lock:
            return tuple(
                (root, order) for name, root, order in self._held if part is None or name == part
            )


class BatchReservation:
    """The room of one confirmed batch of removals in the recovery folder (0.8.64).

    Its check reserves the room once (:meth:`holder`); every copy it leaves in recovery is counted
    (:meth:`kept`); when the batch ends, however it ends, exactly that stays counted and the rest
    goes back (:meth:`close`, once; used as a context manager). A removal inside the batch checks
    again just before its own copy: it takes its share out first (:meth:`lend`) and its own check
    reserves it here, so no copy is counted twice. A check that reserved nothing (the folder was
    not counted yet, or every check counts it) holds nothing, and nothing is counted for it."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: list[tuple[Path, int, int, int]] = []
        self._kept = (0, 0)
        self._closed = False

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def holder(self, root: Path, files: int, size: int) -> Callable[[int], None]:
        """``on_reserved`` for a check of ``root`` that reserves ``files`` and ``size``."""

        def hold(order: int) -> None:
            with self._lock:
                if not self._closed:
                    self._entries.append((root, order, files, size))
                    return
            release_recovery_reservation(root, order)

        return hold

    def lend(self, files: int, size: int) -> None:
        """Give back the share one removal of this batch is about to check and reserve itself."""

        with self._lock:
            place = next(
                (index for index, entry in enumerate(self._entries) if entry[2] >= files), None
            )
            if place is None:
                return
            root, order, held_files, held_size = self._entries[place]
            rest = (held_files - files, max(0, held_size - size))
            orders = split_recovery_reservation(root, order, [rest, (files, held_size - rest[1])])
            if not orders:  # already gone (a walk carried nothing of it)
                del self._entries[place]
                return
            self._entries[place] = (root, orders[0], *rest)
        release_recovery_reservation(root, orders[1])

    def kept(self, files: int, size: int) -> None:
        """Copies this batch left in recovery (or may have left: a removal that failed once its
        copy was recorded)."""

        with self._lock:
            self._kept = (self._kept[0] + files, self._kept[1] + size)

    def close(self) -> None:
        """The batch ended: what it kept stays counted, the rest goes back."""

        with self._lock:
            if self._closed:
                return
            self._closed = True
            entries, self._entries = self._entries, []
            files, size = self._kept
        for root, order, held_files, held_size in entries:
            stays = (min(files, held_files), min(size, held_size))
            files, size = files - stays[0], size - stays[1]
            if stays == (held_files, held_size):
                continue
            if stays == (0, 0):
                release_recovery_reservation(root, order)
                continue
            orders = split_recovery_reservation(
                root, order, [stays, (held_files - stays[0], held_size - stays[1])]
            )
            if orders:
                release_recovery_reservation(root, orders[1])
        if entries and (files or size):
            reserve_recovery_space(entries[0][0], files, size)


def owns_batch_reservation[**P, R](method: Callable[P, R]) -> Callable[P, R]:
    """Give a confirmed batch its room as ``_room`` and close it however the batch ends; a batch
    run inside another one shares that one's."""

    @functools.wraps(method)
    def run(*args: P.args, **kwargs: P.kwargs) -> R:
        if kwargs.get("_room") is not None:
            return method(*args, **kwargs)
        with BatchReservation() as room:
            kwargs["_room"] = room
            return method(*args, **kwargs)

    return run


__all__ = [
    "CONVERSION",
    "COVER",
    "PARKED",
    "ROLLBACK",
    "TAG",
    "ApplyReservation",
    "BatchReservation",
    "owns_batch_reservation",
]
