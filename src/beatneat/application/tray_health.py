"""Numbers the local server can release on an explicit health request."""

from __future__ import annotations

from dataclasses import dataclass, fields

_MAX_TIME = 253402214399


@dataclass(frozen=True, slots=True)
class HealthFacts:
    """No paths, addresses, settings documents, task arguments or error strings."""

    backup_days: int
    warn_percent: int
    database_bytes: int | None = None
    data_free: int | None = None
    data_total: int | None = None
    backup_time: int | None = None
    backup_bytes: int | None = None
    recovery_time: int | None = None
    interrupted: int | None = None
    step_failures: int | None = None
    earlier: int | None = None
    folders: int | None = None
    checked: int | None = None
    reached: int | None = None
    library_free: int | None = None
    library_total: int | None = None
    plex_answered: int | None = None
    plex_failed: int | None = None
    minimum_percent: int = 5
    backup_required: int | None = None
    recovery_free: int | None = None
    recovery_total: int | None = None
    # 1 when a recovery folder is chosen. Without one there is no drive to report.
    recovery_chosen: int = 0
    # Local role numbers only. A shared volume uses the first matching role.
    recovery_drive: int = 2
    music_drive: int = 3
    invalid_acoustid_application: int = 0

    def disks(self) -> list[tuple[str, int, int]]:
        """Show a drive once even if several folders use it."""
        by_drive: dict[int, tuple[list[str], int, int]] = {}
        for drive, name, free, total in (
            (1, "Data", self.data_free, self.data_total),
            (self.recovery_drive, "Recovery", self.recovery_free, self.recovery_total),
            (self.music_drive, "Music", self.library_free, self.library_total),
        ):
            if free is not None and total is not None:
                names = by_drive.get(drive, ([], free, total))[0]
                by_drive[drive] = ([*names, name], free, total)
        return [(", ".join(labels), free, total) for labels, free, total in by_drive.values()]

    @property
    def backup_shortfall(self) -> bool:
        return (
            self.data_free is not None
            and self.backup_required is not None
            and self.data_free < self.backup_required
        )

    @property
    def space_level(self) -> int:
        """Normal, a neutral hint, or a problem. This does not grant or refuse a write."""
        level = 0
        for _, free, total in self.disks():
            if free * 100 < total * self.minimum_percent:
                return 2
            if free * 100 < total * self.warn_percent:
                level = 1
        return 2 if self.backup_shortfall else level


def decode_facts(raw: object, *, folders: bool) -> HealthFacts:
    """Validate the complete, fixed set of fields and their relationships."""
    if (
        not isinstance(raw, dict)
        or raw.keys() != {field.name for field in fields(HealthFacts)}
        or any(
            value is not None and (type(value) is not int or not 0 <= value < 2**64)
            for value in raw.values()
        )
    ):
        raise ValueError("Invalid health details.")
    facts = HealthFacts(**raw)
    for free, total in (
        (facts.data_free, facts.data_total),
        (facts.recovery_free, facts.recovery_total),
        (facts.library_free, facts.library_total),
    ):
        if (free is None) != (total is None) or (
            free is not None and total is not None and (total == 0 or free > total)
        ):
            raise ValueError("Invalid disk space.")
    if (
        facts.warn_percent is None
        or not 1 <= facts.warn_percent <= 50
        or facts.minimum_percent is None
        or not 0 <= facts.minimum_percent <= 50
        or facts.invalid_acoustid_application not in (0, 1)
        or facts.recovery_chosen not in (0, 1)
        or facts.recovery_drive not in (1, 2)
        or facts.music_drive not in (1, 2, 3)
        or (facts.recovery_drive == 1 and (facts.data_free is None or facts.recovery_free is None))
        or (facts.music_drive == 1 and facts.data_free is None)
        or (facts.music_drive == 2 and (facts.recovery_free is None or facts.recovery_drive != 2))
        or (facts.music_drive != 3 and facts.library_free is None)
        or (not folders and facts.recovery_free is not None)
        or facts.backup_days is None
        or not 1 <= facts.backup_days <= 365
        or (facts.backup_time is None) != (facts.backup_bytes is None)
        or (facts.plex_answered is not None and facts.plex_failed is not None)
        or any(
            value is not None and value > _MAX_TIME
            for value in (
                facts.backup_time,
                facts.recovery_time,
                facts.plex_answered,
                facts.plex_failed,
            )
        )
    ):
        raise ValueError("Invalid health details.")
    if facts.folders is None:
        if facts.checked is not None or facts.reached is not None or facts.library_free is not None:
            raise ValueError("Unexpected folder details.")
    elif (
        not folders
        or facts.checked is None
        or facts.reached is None
        or not facts.reached <= facts.checked <= facts.folders
        or (not facts.reached and facts.library_free is not None)
    ):
        raise ValueError("Invalid folder counts.")
    return facts
