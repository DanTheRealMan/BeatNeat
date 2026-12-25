"""An explicit preview of existing local facts. No settings, files or servers are queried."""

from __future__ import annotations

import os
import re
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from beatneat import __version__
from beatneat.application.service_control import View
from beatneat.application.tray_logs import LogTail, check_folder
from beatneat.domain.naming import windows_segment_is_safe
from beatneat.file_locations import _verify_open

_STATES = {
    "occupied": "address in use",
    "unreachable": "no answer",
    "down": "stopped unexpectedly",
    "starting": "starting",
    "stopped": "stopped",
    "stopping": "stopping",
    "working": "working",
    "ready": "ready",
    "update": "update waiting",
    "attention": "needs attention",
}


def _system() -> str:
    platform = sys.platform
    if platform == "win32":
        version = sys.getwindowsversion()
        return f"Windows system version {version.major}.{version.minor} build {version.build}"
    uname = getattr(os, "uname", None)
    if platform in ("linux", "darwin") and uname is not None:
        name = "Linux" if platform == "linux" else "Darwin"
        kernel = re.match(r"[0-9]{1,5}(?:\.[0-9]{1,5}){1,3}", uname().release)
        return f"{name} {kernel[0]}" if kernel else name
    return "Other system"


def _number(value: int | None, unit: str = "") -> str:
    if type(value) is int and 0 <= value < 2**64:
        return f"{value:,}{unit}"
    return "unknown"


def _time(value: int | None) -> str:
    if type(value) is int and 0 <= value <= 253402214399:
        return datetime.fromtimestamp(value, UTC).isoformat(sep=" ")
    return "unknown"


def _health(view: View | None) -> list[str]:
    state = _STATES.get(view.state, "unknown") if view is not None else "not checked"
    rows = [f"BeatNeat background server · {state}"]
    if view is None or (facts := view.health) is None:
        return [*rows, "Health details and settings unavailable."]
    if view.observation is not None:
        writer = {"server": "server", "window": "desktop", "another": "another program"}
        rows.append(
            f"Who may change files · {writer.get(view.observation.status.writer, 'unknown')}"
        )
    for name, free, total in facts.disks():
        rows.append(f"{name} · {_number(free)} of {_number(total)} bytes free")
    rows.append(f"Database size · {_number(facts.database_bytes, ' bytes')}")
    rows.append(f"Space needed for a backup · {_number(facts.backup_required, ' bytes')}")
    if facts.backup_time is not None:
        rows.append(
            f"Last backup · {_time(facts.backup_time)} · {_number(facts.backup_bytes, ' bytes')}"
        )
    else:
        rows.append("No database backup on record.")
    rows.append(f"Startup check · {_time(facts.recovery_time)}")
    rows.append(f"Interrupted changes · {_number(facts.interrupted)}")
    rows.append(f"Unsuccessful checks · {_number(facts.step_failures)}")
    rows.append(f"Earlier failures · {_number(facts.earlier)}")
    if facts.folders is not None:
        rows.append(
            f"Music folders · {_number(facts.reached)} of {_number(facts.folders)} reached, "
            f"{_number(facts.checked)} checked"
        )
    if facts.plex_answered is not None:
        rows.append(f"Plex last answered · {_time(facts.plex_answered)}")
    elif facts.plex_failed is not None:
        rows.append(f"Plex did not answer · {_time(facts.plex_failed)}")
    return [
        *rows,
        "",
        "Settings shown in Health",
        f"Backup reminder after {_number(facts.backup_days, ' days')}",
        f"Low space reminder · {_number(facts.warn_percent, ' %')}",
        f"Minimum free space · {_number(facts.minimum_percent, ' %')}",
    ]


def make_report(view: View | None, logs: LogTail) -> str:
    """Freeze a local text snapshot. Only the reader's safe summaries reach this boundary."""
    version = __version__ if re.fullmatch(r"[0-9]+(?:\.[0-9]+){2}", __version__) else "unknown"
    rows = [
        "BeatNeat report for help",
        f"Made {datetime.now().astimezone().isoformat(sep=' ', timespec='seconds')}",
        "No music names, no folders, no keys, no accounts.",
        "",
        f"BeatNeat {version}",
        _system(),
        "",
        "Latest health checks",
        *_health(view),
        "",
        "Recent log entries · up to 500 before filtering",
        "These are short summaries in local time. Original log lines are excluded.",
    ]
    if logs.incomplete:
        rows.append("Some entries could not be read.")
    if not logs.lines:
        rows.append("No summaries available.")
    rows.extend(line.text for line in logs.lines[:500])
    return "\n".join(rows)


def save_report(target: Path, preview: str) -> None:
    """Stage and verify exactly the UTF-8 preview, then publish under a new local name."""
    from beatneat.application.database_maintenance import publish_new_file, require_created_copy
    from beatneat.application.filesystem_safety import discard_created_file

    if target.suffix.casefold() != ".txt" or not windows_segment_is_safe(
        target.name, file_name=True
    ):
        raise OSError("Choose a new text file.")
    folder = check_folder(target.parent)
    parent = folder.lstat()
    data = preview.encode("utf-8")
    fd, name = tempfile.mkstemp(dir=folder, prefix=".beatneat-report-")
    stage = Path(name)
    created = os.fstat(fd)
    try:
        with os.fdopen(fd, "w+b") as stream:
            _verify_open(fd, stage)
            stream.write(data)
            stream.flush()
            os.fsync(fd)
            stream.seek(0)
            if stream.read(len(data) + 1) != data:
                raise OSError("Could not verify the report.")
        if not os.path.samestat(parent, check_folder(folder).lstat()):
            raise OSError("The report folder changed.")
        require_created_copy(stage, created)
        publish_new_file(stage, target)
    except Exception:
        discard_created_file(stage, created)
        raise
