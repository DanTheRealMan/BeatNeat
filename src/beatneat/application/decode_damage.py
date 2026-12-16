"""What the full-decode verification's findings feed (0.8.37 part RP).

The audit (``automation/decode_verify_runs``) stores one result per file
(``db/decode_verify_repository``). Its damage reaches the rest of the application here, always
for the *current* bytes of a Library file (the stored result's size and modification time are the
Library row's):

* **Damaged sources**: a file the decode found damaged, or could not decode, is listed in Review's
  Damaged sources tab and in ``review.damaged_sources.list`` beside the files the integrity audit
  found damaged (:func:`decode_damaged_rows`), with what the decode found in plain words;
* **writes**: under ``decode_verify_damaged_files`` = ``hold`` (the default) it is held like the
  other damaged sources: Approve All leaves it for an explicit one-row decision
  (:func:`held_keys`) and Full Auto refuses it as ``source_recovery_required``
  (:func:`current_damage`); ``list`` only lists it;
* **Unreadable files**: a file ffmpeg could not decode at all is named beside the files whose
  fingerprint failed (``library.unreadable.list`` ``decode_failures``);
* **Home's health**: "12 files failed the full decode check" with Show files
  (:func:`health_decode`), and Analytics' "Full decode check" figure; 0.8.64: and the files that
  play with glitches (information: they are neither held nor listed as damaged sources);
* **Replace from backup**: each damaged MP3 or FLAC names ``audio.replace_from_backup.preview``.

Read-only: small indexed queries.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.decode_verify_repository import (
    DecodeVerifyStore,
    StoredVerification,
    verification_key,
)
from beatneat.domain.decode_verify import DAMAGE_VERDICTS

# The rows the Damaged sources tab adds at most (the operation lists them all, paged).
MAX_ROWS: Final = 5_000
# What every decode finding line starts with, so a reader tells it from the audit's.
FINDING_PREFIX: Final = "Full decode: "


def _plural(count: int, one: str, many: str) -> str:
    return f"{count:,} {one if count == 1 else many}"


def holds_writes(settings: Any) -> bool:
    """Whether decode damage holds automatic writes (``decode_verify_damaged_files``)."""

    return getattr(settings, "decode_verify_damaged_files", "hold") == "hold"


def held_keys(session_factory: sessionmaker[Session], settings: Any) -> frozenset[str]:
    """The normalized paths Approve All leaves for a one-row decision (none under ``list``)."""

    if not holds_writes(settings):
        return frozenset()
    try:
        return DecodeVerifyStore(session_factory).damaged_keys()
    except Exception:  # an older database without the table: nothing is held
        return frozenset()


def current_damage(
    session_factory: sessionmaker[Session], path: Path, size_bytes: int, modified_time_ns: int
) -> StoredVerification | None:
    """The stored damaged (or undecodable) result of ``path`` when it describes these bytes."""

    try:
        stored = DecodeVerifyStore(session_factory).get_many([verification_key(path)])
    except Exception:  # an older database without the table
        return None
    row = stored.get(verification_key(path))
    if row is None or row.status not in DAMAGE_VERDICTS:
        return None
    return row if row.current_for(size_bytes, modified_time_ns) else None


def finding_lines(row: StoredVerification) -> tuple[str, ...]:
    """The plain-words lines of one result's findings (damage first)."""

    ordered = sorted(row.judgement.findings, key=lambda item: item.severity != "damage")
    return tuple(
        f"{FINDING_PREFIX}{finding.text[:1].upper()}{finding.text[1:]}." for finding in ordered
    )


@dataclass(frozen=True, slots=True)
class DecodeDamagedRow:
    """One file the decode found damaged, as the Damaged sources tab shows it."""

    path: Path
    artist: str | None
    title: str | None
    album: str | None
    status: str
    findings: tuple[str, ...]


def decode_damaged_rows(
    session_factory: sessionmaker[Session],
    *,
    exclude: Iterable[str] = (),
    limit: int = MAX_ROWS,
) -> list[DecodeDamagedRow]:
    """The current Library files the decode found damaged or could not decode, by path, without
    the normalized paths of ``exclude`` (the files the integrity audit already lists)."""

    skipped = set(exclude)
    try:
        rows, _total = DecodeVerifyStore(session_factory).page(
            sorted(DAMAGE_VERDICTS), limit=limit + len(skipped)
        )
    except Exception:  # an older database without the table
        return []
    wanted = [row for row in rows if row.normalized_path not in skipped][:limit]
    if not wanted:
        return []
    tags: dict[str, tuple[str | None, str | None, str | None]] = {}
    with session_factory() as session:
        keys = [row.normalized_path for row in wanted]
        for start in range(0, len(keys), 500):
            chunk = keys[start : start + 500]
            parameters = {f"k{index}": key for index, key in enumerate(chunk)}
            placeholders = ", ".join(f":k{index}" for index in range(len(chunk)))
            for key, artist, title, album in session.execute(
                text(
                    "SELECT normalized_path, artist, title, album FROM inventory_records "  # nosec B608 # bound keys
                    f"WHERE normalized_path IN ({placeholders})"
                ),
                parameters,
            ):
                tags[str(key)] = (artist, title, album)
    return [
        DecodeDamagedRow(
            path=Path(row.path),
            artist=tags.get(row.normalized_path, (None, None, None))[0],
            title=tags.get(row.normalized_path, (None, None, None))[1],
            album=tags.get(row.normalized_path, (None, None, None))[2],
            status=row.status,
            findings=finding_lines(row),
        )
        for row in wanted
    ]


@dataclass(frozen=True, slots=True)
class HealthDecode:
    """Home's full-decode line: the files the decode found damaged (read through the verdict
    index: milliseconds at 310,000 tracks). 0.8.64: ``verified`` and ``in_scope``, the numbers the
    results window shows, are read only when nothing is damaged or plays with glitches, where Home
    says All good."""

    damaged: int = 0
    undecodable: int = 0
    verified: int = 0
    in_scope: int = 0
    by_status: dict[str, int] = field(default_factory=dict)
    # 0.8.59: the check has results (so no line means nothing failed, shown under All good).
    # 0.8.64: a current file was decoded to its end and checked whole.
    checked: bool = False
    # 0.8.64: the current files that play with glitches (information, never damage).
    glitches: int = 0

    @property
    def glitch_line(self) -> str | None:
        """ "5 files play with glitches"; None when none do (0.8.64)."""

        if not self.glitches:
            return None
        noun = "file plays" if self.glitches == 1 else "files play"
        return f"{self.glitches:,} {noun} with glitches"

    @property
    def line(self) -> str | None:
        """ "12 files failed the full decode check (3 can't be decoded)"; None when none did."""

        failed = self.damaged + self.undecodable
        if not failed:
            return None
        detail = f" ({self.undecodable:,} can't be decoded)" if self.undecodable else ""
        return f"{_plural(failed, 'file', 'files')} failed the full decode check{detail}"


def health_decode(session_factory: sessionmaker[Session]) -> HealthDecode:
    """The facts of Home's full-decode line (see the module)."""

    try:
        store = DecodeVerifyStore(session_factory)
        statuses = store.damage_counts()
        checked = bool(statuses) or store.has_results()
        glitches = store.glitch_count() if checked else 0
        verified = in_scope = 0
        if checked and not statuses and not glitches:
            summary = store.summary()
            verified, in_scope = int(summary["verified_current"]), int(summary["in_scope"])
            checked = verified > 0
    except Exception:  # an older database without the table: no line
        return HealthDecode()
    return HealthDecode(
        damaged=int(statuses.get("damaged", 0)),
        undecodable=int(statuses.get("undecodable", 0)),
        verified=verified,
        in_scope=in_scope,
        by_status=statuses,
        checked=checked,
        glitches=glitches,
    )


__all__ = [
    "FINDING_PREFIX",
    "MAX_ROWS",
    "DecodeDamagedRow",
    "HealthDecode",
    "current_damage",
    "decode_damaged_rows",
    "finding_lines",
    "health_decode",
    "held_keys",
    "holds_writes",
]
