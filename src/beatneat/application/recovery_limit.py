"""A recovery limit proposed from the recovery volume (0.7.88 part A).

Example: a planned duplicates run of 13 batches had 11 refused at a 256 GiB limit while the
recovery volume had more than 10 TB free; nothing had forecast it. This module is the pure logic
(no I/O) behind the proposal, the warnings above it, the limit that follows it and the batch
forecast:

* :func:`propose_recovery_limit`: the current usage of the recovery folder plus
  ``share_percent`` (``recovery_limit_proposal_share_percent``, 1-90) of the volume's free space
  beyond the low-disk reserve (``recovery_min_free_percent`` of the volume's size), rounded down
  to a tidy number. It never proposes a value that could use all available space: with headroom
  ``H = free - reserve > 0`` the proposal ``P`` satisfies ``usage <= P <= usage + share * H <
  usage + H``, so at least the reserve and ``(100 - share)%`` of the headroom stay free. Without
  headroom it proposes the current usage (no growth) and says why. A file-count proposal follows
  from the space proposal at the folder's average file size.
* :func:`recovery_limit_warnings`: a manual limit above the proposal is allowed with a warning,
  and with a stronger one when it is more than the volume could hold (``usage + free -
  reserve``): the recovery folder could then fill the disk before the limit stops a write.
* :func:`effective_recovery_limits`: ``recovery_limit_sizing`` ``follow_proposal`` makes the
  proposal of each measurement the enforced limit (never above it); ``manual`` keeps the saved
  values.
* :func:`forecast_recovery_batches`: a planned run's batches judged one after another against
  the evolving usage, as each batch's own check will judge it at execute.
"""

from __future__ import annotations

import ntpath
import os
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Literal

RecoveryLimitSizing = Literal["manual", "follow_proposal"]
SIZING_MODES: Final = ("manual", "follow_proposal")
MIN_SHARE_PERCENT: Final = 1
MAX_SHARE_PERCENT: Final = 90
DEFAULT_SHARE_PERCENT: Final = 50
# The bounds of recovery_max_bytes and recovery_max_file_count (config.UserSettings).
MAX_PROPOSED_BYTES: Final = 1024**5
MAX_PROPOSED_FILE_COUNT: Final = 1_000_000
KIB: Final = 1024
MIB: Final = 1024**2
GIB: Final = 1024**3
_DRIVE_REMOTE: Final = 4
# A drive letter and a separator (or nothing more), or a backslash UNC ``\\server\share``:
# Windows syntax no POSIX path means (0.7.95, recovery_volume_label).
_WINDOWS_VOLUME: Final = re.compile(r"^(?:[A-Za-z]:(?:[\\/]|$)|\\\\[^\\/]+\\[^\\/])")
_SIZE_LIMITED_MODES: Final = frozenset({"disk_space", "both"})
_COUNT_LIMITED_MODES: Final = frozenset({"file_count", "both"})


def format_bytes(value: int) -> str:
    """``256.4 GiB`` (bytes, KiB, MiB, GiB, TiB; one decimal above bytes)."""

    amount = float(value)
    for unit in ("bytes", "KiB", "MiB", "GiB", "TiB"):
        if abs(amount) < 1024 or unit == "TiB":
            precision = 0 if unit == "bytes" else 1
            return f"{amount:.{precision}f} {unit}"
        amount /= 1024
    raise AssertionError("unreachable")


def format_limit(value: int) -> str:
    """A limit as Settings shows it: ``4,500 GiB`` for a whole number of GiB, else bytes."""

    if value >= GIB and value % GIB == 0:
        return f"{value // GIB:,} GiB"
    return format_bytes(value)


def recovery_volume_label(path: str | Path) -> str:
    """The volume a recovery folder is on: ``M:``, ``\\\\server\\share`` or ``/`` (no I/O).

    0.7.95: a drive (``M:\\...``) or ``\\\\server\\share`` path is read in Windows syntax on every
    host, so a path recorded on Windows (a measurement's ``root_key``) has the same label on
    Linux; other paths keep the host's own reading. On Windows every path reads as before.
    """

    text = str(path)
    drive, _rest = os.path.splitdrive(text)
    if not drive and _WINDOWS_VOLUME.match(text):
        drive, _rest = ntpath.splitdrive(text)
    if len(drive) == 2 and drive[1] == ":":
        return drive.upper()
    if drive:
        return drive
    return "/" if text.startswith("/") else ""


def recovery_volume_kind(path: str | Path) -> Literal["local", "network", "unknown"]:
    """``network`` for a UNC path or a mapped network drive, ``local`` for another drive.

    One ``GetDriveTypeW`` call on Windows (no walk); ``unknown`` elsewhere or when it fails.
    """

    label = recovery_volume_label(path)
    if label.startswith(("\\\\", "//")):
        return "network"
    if sys.platform != "win32" or len(label) != 2 or label[1] != ":":
        return "unknown"
    try:
        import ctypes

        kind = int(ctypes.windll.kernel32.GetDriveTypeW(f"{label}\\"))
    except (AttributeError, OSError, ValueError):
        return "unknown"
    if kind == _DRIVE_REMOTE:
        return "network"
    return "local" if kind > 1 else "unknown"


def tidy_floor(value: int, *, above: int) -> int:
    """The tidiest number at most ``value`` that is still greater than ``above``.

    Tidy: two significant figures of GiB from 10 GiB (4,540.3 GiB -> 4,500 GiB), whole GiB from
    1 GiB, then two significant figures of MiB, whole MiB, and finally ``value`` itself.
    """

    for step in _tidy_steps(value):
        candidate = value // step * step
        if candidate > above:
            return candidate
    return value


def _tidy_steps(value: int) -> tuple[int, ...]:
    steps: list[int] = []
    for unit in (GIB, MIB):
        whole = value // unit
        if whole >= 10:
            steps.append(int(10 ** (len(str(whole)) - 2)) * unit)
        if whole >= 1:
            steps.append(unit)
    return (*dict.fromkeys(steps), 1)


def _tidy_count(value: int, *, above: int) -> int:
    if value >= 100:
        step = int(10 ** (len(str(value)) - 2))
        candidate = value // step * step
        if candidate > above:
            return candidate
    return value


@dataclass(frozen=True, slots=True)
class RecoveryLimitProposal:
    """A proposed recovery limit and how it was reached (or why there is none).

    ``code``: ``proposed``; ``no_headroom`` (the proposal is the current usage); without a
    proposal ``no_backup_directory``, ``volume_unreadable``, ``volume_implausible`` or
    ``usage_unreadable``. ``volume_capacity_bytes`` is the most the recovery folder could hold
    while the reserve stays free (``usage + free - reserve``).
    """

    code: str
    available: bool
    proposed_bytes: int | None
    proposed_file_count: int | None
    share_percent: int
    minimum_free_percent: int
    volume: str = ""
    volume_kind: str = "unknown"
    current_bytes: int | None = None
    current_file_count: int | None = None
    disk_total_bytes: int | None = None
    disk_free_bytes: int | None = None
    reserve_bytes: int | None = None
    headroom_bytes: int | None = None
    volume_capacity_bytes: int | None = None
    capped: bool = False
    summary: str = ""
    explanation: str = ""
    file_count_explanation: str = ""

    @property
    def volume_name(self) -> str:
        return self.volume or "the recovery volume"


def _volume_phrase(volume: str, kind: str) -> str:
    name = volume or "the recovery volume"
    return (
        f"{name} (a network volume; its sizes are as its server reports them)"
        if (kind == "network")
        else name
    )


def unavailable_recovery_proposal(
    code: str,
    reason: str,
    *,
    share_percent: int,
    minimum_free_percent: int,
    volume: str = "",
    volume_kind: str = "unknown",
) -> RecoveryLimitProposal:
    """No proposal, with the reason (a volume or folder that cannot be measured)."""

    return RecoveryLimitProposal(
        code=code,
        available=False,
        proposed_bytes=None,
        proposed_file_count=None,
        share_percent=share_percent,
        minimum_free_percent=minimum_free_percent,
        volume=volume,
        volume_kind=volume_kind,
        summary=f"No proposed limit: {reason}",
        explanation=f"No recovery limit is proposed: {reason}",
        file_count_explanation="No file-count limit is proposed without a space proposal.",
    )


def validate_proposal_settings(share_percent: int, sizing: str) -> None:
    if (
        isinstance(share_percent, bool)
        or not isinstance(share_percent, int)
        or not MIN_SHARE_PERCENT <= share_percent <= MAX_SHARE_PERCENT
    ):
        raise ValueError(
            f"The proposal's share of free space must be {MIN_SHARE_PERCENT}-"
            f"{MAX_SHARE_PERCENT} percent."
        )
    if sizing not in SIZING_MODES:
        raise ValueError("Recovery limit sizing must be manual or follow_proposal.")


def propose_recovery_limit(
    *,
    current_bytes: int,
    current_file_count: int,
    disk_total_bytes: int,
    disk_free_bytes: int,
    minimum_free_percent: int,
    share_percent: int,
    volume: str = "",
    volume_kind: str = "unknown",
) -> RecoveryLimitProposal:
    """The proposed recovery limit for one measurement (see the module)."""

    validate_proposal_settings(share_percent, "manual")
    if (
        isinstance(minimum_free_percent, bool)
        or not isinstance(minimum_free_percent, int)
        or not 0 <= minimum_free_percent <= 50
    ):
        raise ValueError("Minimum free disk percentage must be between 0 and 50.")
    if current_bytes < 0 or current_file_count < 0:
        return unavailable_recovery_proposal(
            "usage_unreadable",
            "the recovery folder's usage is unknown.",
            share_percent=share_percent,
            minimum_free_percent=minimum_free_percent,
            volume=volume,
            volume_kind=volume_kind,
        )
    if disk_total_bytes <= 0 or disk_free_bytes < 0 or disk_free_bytes > disk_total_bytes:
        return unavailable_recovery_proposal(
            "volume_implausible",
            f"{volume or 'the recovery volume'} reported an implausible size "
            f"({format_bytes(max(0, disk_free_bytes))} free of "
            f"{format_bytes(max(0, disk_total_bytes))}).",
            share_percent=share_percent,
            minimum_free_percent=minimum_free_percent,
            volume=volume,
            volume_kind=volume_kind,
        )
    reserve = -(-disk_total_bytes * minimum_free_percent // 100)
    headroom = disk_free_bytes - reserve
    capacity = current_bytes + headroom
    growth = max(0, headroom) * share_percent // 100
    where = _volume_phrase(volume, volume_kind)
    keeping = f"keeping {minimum_free_percent}% free"
    free_text = format_bytes(disk_free_bytes)
    noun = "file" if current_file_count == 1 else "files"
    held = (
        f"The recovery folder holds {format_bytes(current_bytes)} in "
        f"{current_file_count:,} {noun} on {where}, which has {free_text} free of "
        f"{format_bytes(disk_total_bytes)}."
    )
    if growth <= 0:
        proposed = current_bytes
        code = "no_headroom"
        capped = False
        explanation = (
            f"{held} The {minimum_free_percent}% low-disk reserve is "
            f"{format_bytes(reserve)}, so there is no headroom beyond it: the proposal is the "
            f"current usage ({format_bytes(current_bytes)}), and every write that adds to the "
            "recovery folder is refused until space is freed (Retention, Clear all backups), "
            "the backup directory moves to a larger volume or the reserve is lowered."
        )
    else:
        raw = current_bytes + growth
        capped = raw > MAX_PROPOSED_BYTES
        proposed = MAX_PROPOSED_BYTES if capped else tidy_floor(raw, above=current_bytes)
        code = "proposed"
        explanation = (
            f"{held} Keeping the {minimum_free_percent}% low-disk reserve "
            f"({format_bytes(reserve)}) free leaves {format_bytes(headroom)} of headroom; the "
            f"proposal is the current usage plus {share_percent}% of that headroom, rounded "
            f"down: {format_limit(proposed)}. It always leaves the reserve and "
            f"{100 - share_percent}% of the headroom free, so it can never use all of the "
            f"volume's free space; the most the recovery folder could hold while keeping the "
            f"reserve is {format_bytes(capacity)}."
            + (" Capped at the setting's maximum of 1 PiB." if capped else "")
        )
    summary = (
        f"Proposed: {format_limit(proposed)} (based on {free_text} free on "
        f"{volume or 'the recovery volume'}, {keeping})"
    )
    if code == "no_headroom":
        summary += "; no headroom beyond the reserve"
    count, count_text = _proposed_file_count(
        proposed, current_bytes=current_bytes, current_file_count=current_file_count
    )
    return RecoveryLimitProposal(
        code=code,
        available=True,
        proposed_bytes=proposed,
        proposed_file_count=count,
        current_bytes=current_bytes,
        current_file_count=current_file_count,
        disk_total_bytes=disk_total_bytes,
        disk_free_bytes=disk_free_bytes,
        reserve_bytes=reserve,
        headroom_bytes=headroom,
        volume_capacity_bytes=capacity,
        capped=capped,
        summary=summary,
        explanation=explanation,
        file_count_explanation=count_text,
        share_percent=share_percent,
        minimum_free_percent=minimum_free_percent,
        volume=volume,
        volume_kind=volume_kind,
    )


def _proposed_file_count(
    proposed_bytes: int, *, current_bytes: int, current_file_count: int
) -> tuple[int | None, str]:
    if current_file_count <= 0 or current_bytes <= 0:
        return None, (
            "No file-count limit is proposed: the recovery folder is empty, so there is no "
            "average file size to turn the space proposal into a count."
        )
    average = current_bytes / current_file_count
    raw = min(MAX_PROPOSED_FILE_COUNT, proposed_bytes * current_file_count // current_bytes)
    count = max(current_file_count, _tidy_count(raw, above=current_file_count))
    if raw >= MAX_PROPOSED_FILE_COUNT:
        count = max(current_file_count, MAX_PROPOSED_FILE_COUNT)
    return count, (
        f"{count:,} files: the space proposal at the recovery folder's average of "
        f"{format_bytes(round(average))} per file ({current_file_count:,} files now)"
        + (", capped at the setting's maximum." if raw >= MAX_PROPOSED_FILE_COUNT else ".")
    )


@dataclass(frozen=True, slots=True)
class RecoveryLimitWarning:
    """A warning about saved limits (never a refusal).

    ``code``: ``above_proposal``; ``beyond_volume`` (level ``strong``: more than the volume could
    hold while keeping its reserve, so the folder could fill the disk); ``proposal_unavailable``.
    """

    code: str
    level: Literal["warning", "strong"]
    setting: str
    message: str


def recovery_limit_warnings(
    proposal: RecoveryLimitProposal | None,
    *,
    mode: str,
    sizing: str,
    maximum_bytes: int,
    maximum_file_count: int,
) -> tuple[RecoveryLimitWarning, ...]:
    """What a caller is warned of for these limits on this volume (see the module)."""

    if proposal is None:
        return ()
    if not proposal.available:
        if sizing == "follow_proposal" and mode != "disabled":
            return (
                RecoveryLimitWarning(
                    "proposal_unavailable",
                    "warning",
                    "recovery_limit_sizing",
                    "The limit is set to follow the proposal, but "
                    + proposal.explanation[0].lower()
                    + proposal.explanation[1:]
                    + " The saved limits apply until the volume can be measured.",
                ),
            )
        return ()
    if sizing == "follow_proposal":
        return ()
    warnings: list[RecoveryLimitWarning] = []
    capacity = int(proposal.volume_capacity_bytes or 0)
    reserve_text = f"its {proposal.minimum_free_percent}% reserve"
    where = proposal.volume_name
    if mode in _SIZE_LIMITED_MODES and proposal.proposed_bytes is not None:
        if maximum_bytes > capacity:
            held = format_bytes(int(proposal.current_bytes or 0))
            free = format_bytes(int(proposal.disk_free_bytes or 0))
            reserve = format_bytes(int(proposal.reserve_bytes or 0))
            warnings.append(
                RecoveryLimitWarning(
                    "beyond_volume",
                    "strong",
                    "recovery_max_bytes",
                    f"Maximum recovery space {format_limit(maximum_bytes)} is more than {where} "
                    f"could hold while keeping {reserve_text}: at most "
                    f"{format_bytes(max(0, capacity))} ({held} in the recovery folder plus "
                    f"{free} free, minus the {reserve} reserve), so the recovery folder could "
                    f"fill the disk before this limit stops a write. {proposal.summary}.",
                )
            )
        elif maximum_bytes > proposal.proposed_bytes:
            warnings.append(
                RecoveryLimitWarning(
                    "above_proposal",
                    "warning",
                    "recovery_max_bytes",
                    f"Maximum recovery space {format_limit(maximum_bytes)} is above the "
                    f"proposal. {proposal.summary}. It is allowed, but it lets the recovery "
                    f"folder take more than {proposal.share_percent}% of the free space beyond "
                    f"the reserve on {where}.",
                )
            )
    count = proposal.proposed_file_count
    if mode in _COUNT_LIMITED_MODES and count is not None and maximum_file_count > count:
        current_files = int(proposal.current_file_count or 0)
        current_bytes = int(proposal.current_bytes or 0)
        projected_bytes = (
            maximum_file_count * current_bytes // current_files if current_files else 0
        )
        if mode == "file_count" and projected_bytes > capacity:
            warnings.append(
                RecoveryLimitWarning(
                    "beyond_volume",
                    "strong",
                    "recovery_max_file_count",
                    f"Maximum recovery files {maximum_file_count:,} at the folder's average "
                    f"file size is about {format_bytes(projected_bytes)}, more than {where} could "
                    f"hold while keeping {reserve_text} ({format_bytes(max(0, capacity))}); with "
                    "only the file count limited, the recovery folder could fill the disk. "
                    f"Proposed: {count:,} files.",
                )
            )
        else:
            average = format_bytes(current_bytes // current_files) if current_files else "?"
            warnings.append(
                RecoveryLimitWarning(
                    "above_proposal",
                    "warning",
                    "recovery_max_file_count",
                    f"Maximum recovery files {maximum_file_count:,} is above the proposed "
                    f"{count:,} files (the space proposal at the recovery folder's average of "
                    f"{average} per file). It is allowed.",
                )
            )
    return tuple(warnings)


@dataclass(frozen=True, slots=True)
class EffectiveRecoveryLimits:
    """The limits a check enforces: the saved values, or the proposal they follow."""

    maximum_bytes: int
    maximum_file_count: int
    bytes_source: Literal["setting", "proposal"]
    file_count_source: Literal["setting", "proposal"]


def effective_recovery_limits(
    proposal: RecoveryLimitProposal | None,
    *,
    sizing: str,
    maximum_bytes: int,
    maximum_file_count: int,
) -> EffectiveRecoveryLimits:
    """``follow_proposal`` with a proposal: the proposal (never above it); else the settings."""

    if sizing != "follow_proposal" or proposal is None or not proposal.available:
        return EffectiveRecoveryLimits(maximum_bytes, maximum_file_count, "setting", "setting")
    proposed_bytes = int(proposal.proposed_bytes or 0)
    if proposal.proposed_file_count is None:
        return EffectiveRecoveryLimits(proposed_bytes, maximum_file_count, "proposal", "setting")
    return EffectiveRecoveryLimits(
        proposed_bytes, proposal.proposed_file_count, "proposal", "proposal"
    )


# -- the batch forecast ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RecoveryLimitPolicy:
    """The saved recovery settings a forecast judges batches with."""

    mode: str
    maximum_file_count: int
    maximum_bytes: int
    minimum_free_percent: int
    share_percent: int = DEFAULT_SHARE_PERCENT
    sizing: str = "manual"


@dataclass(frozen=True, slots=True)
class BatchForecast:
    index: int
    need_files: int
    need_bytes: int
    status: Literal["fits", "exceeds"]
    projected_files: int
    projected_bytes: int
    limit_file_count: int
    limit_bytes: int
    limit_source: str
    proposed_bytes: int | None
    exceeded: tuple[str, ...] = ()
    over_files: int = 0
    over_bytes: int = 0
    low_disk_warning: bool = False


@dataclass(frozen=True, slots=True)
class RecoveryForecast:
    """A planned run's batches against the recovery limits (``fits`` or ``exceeds``)."""

    status: Literal["fits", "exceeds", "not_limited"]
    headline: str
    batches: tuple[BatchForecast, ...]
    batches_exceeding: int
    first_exceeding: int | None
    need_files: int
    need_bytes: int
    current_files: int
    current_bytes: int
    limit_file_count: int
    limit_bytes: int
    limit_source: str
    need_more_bytes: int
    need_more_files: int
    proposal: RecoveryLimitProposal
    mode: str
    sizing: str
    low_disk_warning: bool
    note: str = field(
        default=(
            "Each batch is judged against the usage after the batches before it that fit, as "
            "its own check judges it at execute (the recovery copies are assumed to take free "
            "space on the recovery volume); a batch that exceeds is refused and the later "
            "batches that still fit what is left are attempted."
        )
    )


def forecast_recovery_batches(
    needs: Sequence[tuple[int, int]],
    *,
    current_file_count: int,
    current_bytes: int,
    disk_total_bytes: int,
    disk_free_bytes: int,
    policy: RecoveryLimitPolicy,
    volume: str = "",
    volume_kind: str = "unknown",
) -> RecoveryForecast:
    """Judge each batch's ``(files, bytes)`` recovery need in order (see the module)."""

    files, used, free = current_file_count, current_bytes, disk_free_bytes

    def propose(at_files: int, at_bytes: int, at_free: int) -> RecoveryLimitProposal:
        return propose_recovery_limit(
            current_bytes=at_bytes,
            current_file_count=at_files,
            disk_total_bytes=disk_total_bytes,
            disk_free_bytes=max(0, at_free),
            minimum_free_percent=policy.minimum_free_percent,
            share_percent=policy.share_percent,
            volume=volume,
            volume_kind=volume_kind,
        )

    def limits(proposal: RecoveryLimitProposal) -> EffectiveRecoveryLimits:
        return effective_recovery_limits(
            proposal,
            sizing=policy.sizing,
            maximum_bytes=policy.maximum_bytes,
            maximum_file_count=policy.maximum_file_count,
        )

    start = propose(files, used, free)
    start_limits = limits(start)
    count_limited = policy.mode in _COUNT_LIMITED_MODES
    size_limited = policy.mode in _SIZE_LIMITED_MODES
    results: list[BatchForecast] = []
    low_disk = False
    for index, (need_files, need_bytes) in enumerate(needs):
        proposal = propose(files, used, free)
        current = limits(proposal)
        projected_files = files + need_files
        projected_bytes = used + need_bytes
        exceeded: list[str] = []
        if count_limited and projected_files > current.maximum_file_count:
            exceeded.append("file_count")
        if size_limited and projected_bytes > current.maximum_bytes:
            exceeded.append("disk_space")
        projected_free = max(0, free - need_bytes)
        warn = (
            policy.minimum_free_percent > 0
            and disk_total_bytes > 0
            and projected_free / disk_total_bytes * 100 < policy.minimum_free_percent
        )
        results.append(
            BatchForecast(
                index=index,
                need_files=need_files,
                need_bytes=need_bytes,
                status="exceeds" if exceeded else "fits",
                projected_files=projected_files,
                projected_bytes=projected_bytes,
                limit_file_count=current.maximum_file_count,
                limit_bytes=current.maximum_bytes,
                limit_source=current.bytes_source,
                proposed_bytes=proposal.proposed_bytes,
                exceeded=tuple(exceeded),
                over_files=max(0, projected_files - current.maximum_file_count)
                if "file_count" in exceeded
                else 0,
                over_bytes=max(0, projected_bytes - current.maximum_bytes)
                if "disk_space" in exceeded
                else 0,
                low_disk_warning=warn and not exceeded,
            )
        )
        if not exceeded:
            files, used, free = projected_files, projected_bytes, projected_free
            low_disk = low_disk or warn
    total_files = sum(item[0] for item in needs)
    total_bytes = sum(item[1] for item in needs)
    exceeding = [item for item in results if item.status == "exceeds"]
    if policy.sizing == "follow_proposal" and start_limits.bytes_source == "proposal":
        # The limit grows with the folder: what does not fit is the refused batches' need.
        need_more_bytes = sum(item.need_bytes for item in exceeding if item.over_bytes)
        need_more_files = sum(item.need_files for item in exceeding if item.over_files)
    else:
        need_more_bytes = (
            max(0, current_bytes + total_bytes - start_limits.maximum_bytes) if size_limited else 0
        )
        need_more_files = (
            max(0, current_file_count + total_files - start_limits.maximum_file_count)
            if count_limited
            else 0
        )
    status: Literal["fits", "exceeds", "not_limited"] = (
        "not_limited" if policy.mode == "disabled" else "exceeds" if exceeding else "fits"
    )
    headline = _forecast_headline(
        status,
        batches=len(results),
        exceeding=len(exceeding),
        current_bytes=current_bytes,
        total_bytes=total_bytes,
        need_more_bytes=need_more_bytes,
        need_more_files=need_more_files,
        limits=start_limits,
        proposal=start,
        policy=policy,
        low_disk=low_disk,
    )
    return RecoveryForecast(
        status=status,
        headline=headline,
        batches=tuple(results),
        batches_exceeding=len(exceeding),
        first_exceeding=exceeding[0].index if exceeding else None,
        need_files=total_files,
        need_bytes=total_bytes,
        current_files=current_file_count,
        current_bytes=current_bytes,
        limit_file_count=start_limits.maximum_file_count,
        limit_bytes=start_limits.maximum_bytes,
        limit_source=start_limits.bytes_source,
        need_more_bytes=need_more_bytes,
        need_more_files=need_more_files,
        proposal=start,
        mode=policy.mode,
        sizing=policy.sizing,
        low_disk_warning=low_disk,
    )


def _forecast_headline(
    status: str,
    *,
    batches: int,
    exceeding: int,
    current_bytes: int,
    total_bytes: int,
    need_more_bytes: int,
    need_more_files: int,
    limits: EffectiveRecoveryLimits,
    proposal: RecoveryLimitProposal,
    policy: RecoveryLimitPolicy,
    low_disk: bool,
) -> str:
    projected = format_bytes(current_bytes + total_bytes)
    reserve = (
        f" Warning: the recovery disk would fall below its {policy.minimum_free_percent}% "
        "low-disk reserve."
        if low_disk
        else ""
    )
    if status == "not_limited":
        return (
            f"The recovery limits are disabled: the {batches} batches would bring the recovery "
            f"folder to {projected}.{reserve}"
        )
    following = limits.bytes_source == "proposal"
    if status == "fits":
        allowed = (
            f"{format_limit(limits.maximum_bytes)} allowed"
            + (" (the proposal it follows)" if following else "")
            if policy.mode in _SIZE_LIMITED_MODES
            else f"{limits.maximum_file_count:,} files allowed"
        )
        return (
            f"All {batches} batches fit the recovery limit: {projected} projected; "
            f"{allowed}.{reserve}"
        )
    parts: list[str] = []
    if following:
        if need_more_bytes:
            parts.append(f"{format_bytes(need_more_bytes)} of recovery copies do not fit")
        if need_more_files:
            parts.append(f"{need_more_files:,} recovery files do not fit")
    else:
        if need_more_bytes:
            parts.append(f"need {format_bytes(need_more_bytes)} more")
        if need_more_files:
            parts.append(f"need {need_more_files:,} more files")
    if proposal.available and proposal.proposed_bytes is not None:
        parts.append(
            f"proposed limit {'now ' if following else ''}{format_limit(proposal.proposed_bytes)}"
        )
    else:
        parts.append("no proposed limit")
    noun = "batch" if exceeding == 1 else "batches"
    which = "the recovery limit that follows the proposal" if following else "the recovery limit"
    text = f"{exceeding} {noun} would exceed {which} ({'; '.join(parts)})."
    capacity = proposal.volume_capacity_bytes
    if proposal.available and capacity is not None and current_bytes + total_bytes > capacity:
        text += (
            f" {proposal.volume_name} cannot hold them all while keeping its "
            f"{policy.minimum_free_percent}% reserve."
        )
    elif (
        not following
        and proposal.available
        and proposal.proposed_bytes is not None
        and current_bytes + total_bytes <= proposal.proposed_bytes
    ):
        text += " Raising Maximum recovery space to the proposal would let every batch run."
    return text + reserve


__all__ = [
    "DEFAULT_SHARE_PERCENT",
    "MAX_SHARE_PERCENT",
    "MIN_SHARE_PERCENT",
    "SIZING_MODES",
    "BatchForecast",
    "EffectiveRecoveryLimits",
    "RecoveryForecast",
    "RecoveryLimitPolicy",
    "RecoveryLimitProposal",
    "RecoveryLimitSizing",
    "RecoveryLimitWarning",
    "effective_recovery_limits",
    "forecast_recovery_batches",
    "format_bytes",
    "format_limit",
    "propose_recovery_limit",
    "recovery_limit_warnings",
    "recovery_volume_kind",
    "recovery_volume_label",
    "tidy_floor",
    "unavailable_recovery_proposal",
    "validate_proposal_settings",
]
