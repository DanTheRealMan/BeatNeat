"""What each paused desktop job keeps beside its remaining scope, checked before it is restored.

0.8.62 (T0991): a checkpoint is read back at start-up (``application/job_checkpoints.py``), and a
damaged or unexpected one must never stop BeatNeat from opening or make a job continue from a
place it can't use. Each job that keeps a checkpoint names here the details it writes and their
types; a checkpoint of a job not named here, or whose details don't match, is set aside with a
plain notice instead of being offered for Continue. Details a later version adds are allowed (only
the fields named here are checked), so a newer field never sets a good checkpoint aside.

``JOB_NAMES`` gives each job's name in the words the notices use.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Final

type Check = Callable[[object], bool]


def _bool(value: object) -> bool:
    return isinstance(value, bool)


def _int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _text(value: object) -> bool:
    return isinstance(value, str)


def _optional(check: Check) -> Check:
    return lambda value: value is None or check(value)


def _one_of(*choices: str) -> Check:
    return lambda value: isinstance(value, str) and value in choices


def _mapping(value: object) -> bool:
    return isinstance(value, Mapping)


def _texts(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _text_mapping(value: object) -> bool:
    return isinstance(value, Mapping) and all(
        isinstance(key, str) and isinstance(item, str) for key, item in value.items()
    )


def _walk(value: object) -> bool:
    """The coverage check's place in its folder walk (``application/library_coverage``)."""

    if not isinstance(value, Mapping):
        return False
    roots = value.get("roots", [])
    return (
        _int(value.get("version"))
        and _texts(value.get("pending", []))
        and _int(value.get("root_index", 0))
        and isinstance(roots, list)
        and all(isinstance(root, Mapping) for root in roots)
    )


def _dedupe_plans(value: object) -> bool:
    """The groups left of a removal that BeatNeat before 0.9.10 paused."""

    if not isinstance(value, list):
        return False
    for item in value:
        if not isinstance(item, Mapping):
            return False
        if not (
            _text(item.get("digest"))
            and _text(item.get("keep"))
            and _int(item.get("score"))
            and _texts(item.get("remove"))
            and _optional(_bool)(item.get("tied"))
        ):
            return False
    return True


def _chosen_files(value: object) -> bool:
    return isinstance(value, list) and all(
        isinstance(item, list)
        and len(item) == 3
        and _text(item[0])
        and _int(item[1])
        and _int(item[2])
        for item in value
    )


def _chosen_groups(value: object) -> bool:
    """The groups left of a removal in Fingerprint look-alikes, as the person decided them
    (``application/look_alikes.ChosenGroup.document``)."""

    return isinstance(value, list) and all(
        isinstance(item, Mapping)
        and _text(item.get("digest"))
        and _int(item.get("duration_ms"))
        and _chosen_files(item.get("stays"))
        and _chosen_files(item.get("goes"))
        for item in value
    )


def _backup_entries(value: object) -> bool:
    """The backup folders a paused Clear all backups or retention dry run checked
    (``application/backup_retention.entry_document``)."""

    if not isinstance(value, list):
        return False
    for item in value:
        if not isinstance(item, Mapping):
            return False
        files = item.get("files")
        if not (
            _text(item.get("operation_id"))
            and _text(item.get("path"))
            and _text(item.get("last_event_at"))
            and isinstance(files, list)
            and all(
                isinstance(row, list)
                and len(row) == 5
                and isinstance(row[0], str)
                and all(_int(part) for part in row[1:])
                for row in files
            )
        ):
            return False
    return True


# Each job's details: field name -> check (a field left out of a checkpoint is not checked;
# the job reads it with its own default).
_TRACK_SERVER_RUN: Final[Mapping[str, Check]] = {
    "operation": _text,
    "run_id": _text,
    "segment": _optional(_int),
}
DETAILS: Final[Mapping[str, Mapping[str, Check]]] = {
    "fingerprint": {"automatic": _bool},
    "audio_integrity": {},
    "identification": {"mode": _one_of("identification", "deep_research"), "listed": _texts},
    "library_coverage": {"walk": _walk, "files_seen": _int},
    "library_delete": {"server": _bool, "server_run_id": _optional(_text)},
    "auto_deduplicate": {
        "groups": _chosen_groups,
        # Before 0.9.10.
        "plans": _dedupe_plans,
        "destinations": _text_mapping,
        "batch": _optional(_text),
    },
    "unreadable_removal": {},
    "duplicate_swaps": {"confirm_review": _bool},
    "full_auto": {},
    "full_auto_server": {"run_id": _text, "segment": _optional(_int)},
    "track_server_run": _TRACK_SERVER_RUN,
    "backup_clear": {
        "stage": _one_of("preview", "clear"),
        "root": _text,
        "scanned": _backup_entries,
        "files_total": _optional(_int),
        "files_done": _optional(_int),
        "destination": _optional(_text),
    },
    "backup_retention": {
        # "status": the dry run found nothing eligible and paused in its second preview (what
        # Clear All could retire); its checked folders are ``status_scanned``.
        "stage": _one_of("retention", "status"),
        "root": _text,
        "retention_days": _int,
        "scope": _text,
        "scanned": _backup_entries,
        "status_scanned": _backup_entries,
    },
}
# The track menu keeps one checkpoint for each paused job it lists (``track_server_run_<hex>``).
_PREFIXED: Final[Mapping[str, str]] = {"track_server_run_": "track_server_run"}

JOB_NAMES: Final[Mapping[str, str]] = {
    "fingerprint": "Fingerprinting",
    "audio_integrity": "The integrity audit",
    "identification": "Identification or Deep Research",
    "library_coverage": "The coverage check",
    "library_delete": "Moving tracks to the Recycle Bin",
    "auto_deduplicate": "Auto Deduplicate",
    "unreadable_removal": "Removing unreadable files",
    "duplicate_swaps": "The swaps of past removals",
    "full_auto": "Full Auto",
    "full_auto_server": "Full Auto on the background server",
    "track_server_run": "A track menu job",
    "backup_clear": "Clear all backups",
    "backup_retention": "Review eligible backups",
}


def schema_of(job: str) -> Mapping[str, Check] | None:
    """The details a job's checkpoint holds (None: not a job that keeps one)."""

    found = DETAILS.get(job)
    if found is not None:
        return found
    for prefix, name in _PREFIXED.items():
        if job.startswith(prefix):
            return DETAILS[name]
    return None


def details_valid(job: str, details: object) -> bool:
    """``details`` are what ``job`` writes: a mapping whose named fields have their types."""

    schema = schema_of(job)
    if schema is None or not isinstance(details, Mapping):
        return False
    return all(check(details[name]) for name, check in schema.items() if name in details)


def job_name(job: str, label: str = "") -> str:
    """The job's name in plain words, for a notice."""

    found = JOB_NAMES.get(job)
    if found is None:
        for prefix, name in _PREFIXED.items():
            if job.startswith(prefix):
                found = JOB_NAMES[name]
    cleaned = " ".join(label.split())
    return found or cleaned or "A paused job"


def known_job(job: str) -> bool:
    return schema_of(job) is not None


__all__ = ["DETAILS", "JOB_NAMES", "details_valid", "job_name", "known_job", "schema_of"]
