"""Startup recovery remembers the recovery-required entries it already judged (0.7.69).

Every start re-judges each ``RECOVERY_REQUIRED`` file and cover Apply that no rule resolved: it
reads the journal and hashes the files on the share again (measured on 0.7.68: 290 entries,
61 s of a 251 s start, every start, with the same outcome each time). The memo
records, per entry it judged and left as it was, a fingerprint of everything that judgment read:

* the recovery rules (the source of the recovery modules, plus ``RULES_VERSION`` for a rule that
  changes elsewhere);
* the entry's journal (its event count, last sequence and event type);
* every absolute file path its events name (``*path`` keys, also inside the journaled manifest)
  with what ``os.lstat`` says about it: absent, or its size, modification time, change/creation
  time, file ID and device. BeatNeat keeps a file's modification time when it writes it, but a
  write promotes a new staged file, so the file ID and creation time change;
* the same for what a file entry's judgment reads beyond those paths (0.9.9): an Undo's safety
  copy and, by the plan, the backups of its playlists and the copies prepared beside them.

0.9.9: so are the format conversions that a start looked at and left alone (another file has the
place, or the song was taken away since). One that a start could not finish (a full disk, for
example) is not remembered: every start tries it again.

A later start skips an entry whose fingerprint is unchanged and was judged within
``MAX_AGE`` (7 days, so every entry is still judged again at least weekly). Skipping only ever
leaves an entry as it is (recovery-required, listed in History's Recovery attention): the memo
never resolves anything, and History > Reconcile inventory always judges again. A missing,
unreadable or foreign memo file is ignored. The file lives in the cache folder
(``recovery-judgments-v1.json``), holds operation ids, fingerprints and times only (no paths)
and is rewritten after each recovery with the entries of that run.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path, PureWindowsPath
from typing import Any, Final, cast

from beatneat import __version__

RECOVERY_MEMO_FILE_NAME: Final = "recovery-judgments-v1.json"
MEMO_SCHEMA: Final = "mp3-cleaner-recovery-judgments-v1"
# Bump when a recovery rule changes outside the modules in _RULE_MODULES. 2 (0.8.61): the
# superseded rule for Applies past their intent (``superseded_after_promotion``) and the
# path equivalence of mapped drives and UNC paths it compares through
# (``filesystem/path_identity``): every entry an older build judged is judged again.
RULES_VERSION: Final = 2
MAX_AGE: Final = timedelta(days=7)
MAX_PATHS_PER_ENTRY: Final = 64
MAX_ENTRIES: Final = 100_000
_RULE_MODULES: Final = (
    "beatneat.application.artwork_recovery",
    "beatneat.application.file_recovery",
    "beatneat.application.format_conversion_transactions",
    "beatneat.application.kept_playlists",
    "beatneat.application.superseded_apply",
    "beatneat.application.superseded_after_promotion",
    "beatneat.filesystem.path_identity",
    "beatneat.application.interrupted_stage",
    "beatneat.application.playlist_file_transactions",
    "beatneat.application.recovery_availability",
    "beatneat.application.transaction_recovery",
    "beatneat.application.recovery_memo",
)


def rules_digest() -> str:
    """A digest of the recovery rules (their modules' source), else of the version."""

    import importlib

    digest = hashlib.sha256(f"rules-v{RULES_VERSION}".encode())
    for name in _RULE_MODULES:
        try:
            module = importlib.import_module(name)
            source = Path(str(module.__file__)).read_bytes()
        except (ImportError, OSError, TypeError):
            digest.update(f"unreadable:{name}:{__version__}".encode())
            continue
        digest.update(name.encode() + b"\0" + hashlib.sha256(source).digest())
    return digest.hexdigest()


def _is_absolute(value: str) -> bool:
    return Path(value).is_absolute() or PureWindowsPath(value).is_absolute()


def journaled_paths(payloads: Iterable[Mapping[str, object]]) -> list[str]:
    """Every absolute path an entry's events name (``*path`` keys; nested JSON documents)."""

    found: set[str] = set()

    def walk(value: object, key: str = "") -> None:
        if len(found) >= MAX_PATHS_PER_ENTRY:
            return
        if isinstance(value, Mapping):
            for child_key, child in value.items():
                walk(child, str(child_key))
        elif isinstance(value, list | tuple):
            for child in value:
                walk(child, key)
        elif isinstance(value, str):
            text = value.strip()
            if text.startswith("{") and len(text) <= 1_000_000:
                with contextlib.suppress(ValueError):
                    walk(json.loads(text), key)
                return
            if key.endswith("path") and text and "\x00" not in text and _is_absolute(text):
                found.add(text)

    for payload in payloads:
        walk(payload)
    return sorted(found)


def _planned_paths(latest: object) -> set[str]:
    """The paths a judgment reads that no ``*path`` key names: an Undo's safety copy and what
    follows from a plan with playlists. Any other plan isn't read again (it lacks the key)."""

    from beatneat.application.file_recovery import recovery_paths

    payload = getattr(latest, "payload", None)
    if not isinstance(payload, dict):
        return set()
    safety, plan = payload.get("undo_safety"), payload.get("manifest_document")
    found = {safety} if isinstance(safety, str) and _is_absolute(safety) else set()
    if isinstance(plan, str) and '"playlist_edits"' in plan:
        # A plan that can't be read is judged by its journal, as before.
        with contextlib.suppress(AttributeError, KeyError, TypeError, ValueError):
            found.update(str(path) for path in recovery_paths(cast(Any, latest))[0])
    return found


def file_state(path: str) -> list[object]:
    """What ``os.lstat`` says about ``path`` (no content read)."""

    try:
        stat = os.lstat(path)
    except FileNotFoundError:
        return ["absent"]
    except OSError as exc:
        return ["error", exc.errno]
    return [
        stat.st_size,
        stat.st_mtime_ns,
        stat.st_ctime_ns,
        stat.st_ino,
        stat.st_dev,
        stat.st_mode,
    ]


class RecoveryMemo:
    """Judged recovery-required entries and their fingerprints (see the module)."""

    def __init__(
        self,
        path: Path | None,
        *,
        now: Callable[[], datetime] | None = None,
        rules: str | None = None,
        state: Callable[[str], list[object]] = file_state,
    ) -> None:
        self._path = path
        self._now = now or (lambda: datetime.now(UTC))
        self._rules = rules or rules_digest()
        self._state = state
        self._entries = self._load()
        self._kept: dict[str, dict[str, str]] = {}
        self.remembered = 0
        self.judged = 0

    def _load(self) -> dict[str, dict[str, str]]:
        if self._path is None:
            return {}
        try:
            document = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if (
            not isinstance(document, dict)
            or document.get("schema") != MEMO_SCHEMA
            or document.get("rules") != self._rules
            or not isinstance(document.get("entries"), dict)
        ):
            return {}
        entries: dict[str, dict[str, str]] = {}
        for key, value in document["entries"].items():
            if (
                isinstance(key, str)
                and isinstance(value, dict)
                and isinstance(value.get("fingerprint"), str)
                and isinstance(value.get("judged_at"), str)
            ):
                entries[key] = {
                    "fingerprint": value["fingerprint"],
                    "judged_at": value["judged_at"],
                }
        return entries

    def fingerprint(self, events: Sequence[Any]) -> str:
        """The fingerprint of one entry's journal and files (see the module)."""

        latest = events[-1] if events else None
        journaled = journaled_paths(
            event.payload for event in events if isinstance(getattr(event, "payload", None), dict)
        )
        paths = sorted({*journaled, *_planned_paths(latest)})
        document = {
            "rules": self._rules,
            "events": [
                len(events),
                None if latest is None else getattr(latest, "sequence", None),
                None if latest is None else str(getattr(latest, "event_type", "")),
            ],
            "files": [[path, self._state(path)] for path in paths],
        }
        encoded = json.dumps(document, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def unchanged(self, kind: str, operation_id: str, fingerprint: str) -> bool:
        """Whether this entry was judged with exactly this fingerprint within ``MAX_AGE``."""

        key = f"{kind}:{operation_id}"
        entry = self._entries.get(key)
        if entry is None or entry["fingerprint"] != fingerprint:
            return False
        try:
            judged_at = datetime.fromisoformat(entry["judged_at"])
        except ValueError:
            return False
        if judged_at.tzinfo is None:
            judged_at = judged_at.replace(tzinfo=UTC)
        if self._now() - judged_at > MAX_AGE or judged_at > self._now() + timedelta(minutes=5):
            return False
        self._kept[key] = entry
        self.remembered += 1
        return True

    def remember(self, kind: str, operation_id: str, fingerprint: str) -> None:
        """Record that this entry was judged now and left as it was."""

        self.judged += 1
        if len(self._kept) < MAX_ENTRIES:
            self._kept[f"{kind}:{operation_id}"] = {
                "fingerprint": fingerprint,
                "judged_at": self._now().isoformat(),
            }

    def save(self) -> None:
        """Write the entries of this run (judged now or remembered); errors are ignored."""

        if self._path is None:
            return
        document = {"schema": MEMO_SCHEMA, "rules": self._rules, "entries": self._kept}
        temporary = self._path.with_name(self._path.name + ".tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(document, sort_keys=True), encoding="utf-8")
            os.replace(temporary, self._path)
        except OSError:
            with contextlib.suppress(OSError):
                temporary.unlink(missing_ok=True)
