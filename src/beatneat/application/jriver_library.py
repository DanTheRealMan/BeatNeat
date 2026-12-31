"""Read JRiver's library: the Test, the read-only Check and the daily history copy (0.8.63).

All three only read. JRiver's search has no paging, so the library is read **folder by folder**:
the folders are the mapped folders of BeatNeat's own library, and a folder whose answer
passes the 1 MB limit is read again file by file. Each is a long job when run as an operation
run: it stops between folders (Pause, Continue and Cancel), reports its counted progress and a
time left.

* **Test** (:func:`test_connection`): the certificate of an HTTPS address (fingerprint, subject,
  validity, the names it was issued for, and whether the owner trusted it), "alive" and the
  version with its tested range, the log-in, and a mapping suggested from a few files JRiver
  names (never saved on its own). A plain HTTP address on another device adds a note that the
  password travels unencrypted on the home network.
* **Check** (:func:`check_library`): the version, the tag-writing settings JRiver reports (the
  fields BeatNeat manages that JRiver saves in file tags; "Update tags when file info
  changes" is not readable over Media Network, so the Check says where to look), the read-only
  "Everyone" access, counts (entries in mapped folders, matched to BeatNeat's files, broken
  links, library files JRiver lacks) and, when JRiver runs on this computer, the date of its
  newest library backup.
* **History copy** (:func:`copy_history`): each mapped entry's rating, plays and last played,
  kept read-only in the database (``media_server_history_entries``), so a carry still has the
  history when JRiver's own entry is already gone.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from ipaddress import ip_address
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final, Protocol

from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError

from beatneat.application.jriver_follow_up import (
    LABEL,
    JRiverFollowUp,
    JRiverSettings,
    separator_for,
)
from beatneat.application.media_server_settings import (
    NetworkPathMapping,
    absolute_media_server_path,
    local_path_for_server,
    map_network_path,
    relative_media_server_parts,
)
from beatneat.db.inventory_scope import library_files
from beatneat.db.media_server_follow_up import HistoryRow
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.listener_history import stars_to_points
from beatneat.providers.media_server_http import MediaServerRequestError
from beatneat.providers.media_server_jriver import (
    MANAGED_TAG_FIELDS,
    JRiverClient,
    JRiverEntry,
    search_value,
    support_for,
)
from beatneat.providers.server_endpoint import parse_server_endpoint
from beatneat.providers.tls_pin import (
    CertificateError,
    inspect_server_certificate,
    read_certificate_facts,
    system_trusts,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

type Progress = Callable[[int, int, str], None]
SAMPLE_LIMIT: Final = 20
_DISCOVERY_SAMPLES: Final = 5
_BACKUP_LISTING_LIMIT: Final = 500
_FILE_READ_BATCH: Final = 32
_FILE_READ_PROGRESS_SECONDS: Final = 1.0
_LIMITED_COVERAGE: Final = (
    "JRiver returned too many entries for some folders. Only known files were checked there, "
    "so remote-only entries and broken links in those folders may be missing."
)
UPDATE_TAGS_OPTION: Final = "Update tags when file info changes"


@dataclass(frozen=True, slots=True)
class FolderRead:
    local_folder: str
    entries: tuple[JRiverEntry, ...]
    examined_files: tuple[str, ...] | None = None
    next_file: int | None = None

    @property
    def split(self) -> bool:
        return self.examined_files is not None


def inventory_folders(
    factory: sessionmaker[Session], mappings: Sequence[NetworkPathMapping]
) -> dict[str, set[str]]:
    """BeatNeat's mapped folders and their files (from the inventory; no file reads)."""

    folders: dict[str, set[str]] = {}
    with factory() as session:
        rows = session.execute(
            text("SELECT path FROM inventory_records WHERE status != 'unavailable'")
        )
        for (path,) in rows:
            value = str(path)
            if map_network_path(value, mappings) is None:
                continue
            folders.setdefault(str(Path(value).parent), set()).add(value)
    return dict(sorted(folders.items()))


def discovery_samples(session: Session) -> list[str]:
    """0.9.10: the files whose names may be asked for to find a server's folders: the library's
    own, never a removed or a hidden file or one outside its folders."""

    return list(
        session.scalars(
            select(InventoryRecordModel.path)
            .where(*library_files(session))
            .order_by(InventoryRecordModel.id)
            .limit(200)
        )
    )


def _mapping(local: str, mappings: Sequence[NetworkPathMapping]) -> NetworkPathMapping | None:
    for mapping in sorted(mappings, key=lambda item: len(item.local_root), reverse=True):
        if map_network_path(local, (mapping,)) is not None:
            return mapping
    return None


def read_folders(
    client: JRiverClient,
    mappings: Sequence[NetworkPathMapping],
    folders: Mapping[str, set[str]],
    *,
    start: int = 0,
    start_file: int = 0,
    is_cancelled: Callable[[], bool] | None = None,
) -> Iterator[tuple[int, FolderRead]]:
    """Read a folder in one request or yield bounded file batches with a resume position."""

    names = list(folders)
    for index in range(start, len(names)):
        if is_cancelled is not None and is_cancelled():
            return
        local_folder = names[index]
        sample = min(folders[local_folder])
        mapping = _mapping(sample, mappings)
        if mapping is None:
            continue
        separator = separator_for(mapping)
        server_file = map_network_path(sample, (mapping,))
        if server_file is None:
            continue
        server_folder = server_file.rsplit(separator, 1)[0]
        offset = start_file if index == start else 0
        if offset == 0:
            try:
                entries = tuple(client.folder_entries(server_folder, separator))
            except MediaServerRequestError as error:
                if error.reason != "too_large":
                    raise
            else:
                yield index, FolderRead(local_folder, entries)
                continue
        for chunk in _read_known_files(
            client, local_folder, sorted(folders[local_folder]), mapping, offset, is_cancelled
        ):
            yield index, chunk


def _read_known_files(
    client: JRiverClient,
    folder: str,
    files: Sequence[str],
    mapping: NetworkPathMapping,
    offset: int,
    is_cancelled: Callable[[], bool] | None,
) -> Iterator[FolderRead]:
    separator = separator_for(mapping)
    entries: list[JRiverEntry] = []
    examined: list[str] = []
    report_at = time.monotonic() + _FILE_READ_PROGRESS_SECONDS
    for index in range(offset, len(files)):
        if is_cancelled is not None and is_cancelled():
            if examined:
                yield FolderRead(folder, tuple(entries), tuple(examined), index)
            return
        local = files[index]
        server = map_network_path(local, (mapping,))
        if server is not None and (entry := client.entry_by_path(server, separator)) is not None:
            entries.append(entry)
        examined.append(local)
        end = index + 1 == len(files)
        if end or len(examined) >= _FILE_READ_BATCH or time.monotonic() >= report_at:
            yield FolderRead(folder, tuple(entries), tuple(examined), None if end else index + 1)
            entries.clear()
            examined.clear()
            report_at = time.monotonic() + _FILE_READ_PROGRESS_SECONDS


def _copy_manifest(view: JRiverSettings, folders: Mapping[str, set[str]]) -> str:
    """Bind a resume position to the connection and the ordered local file scope."""

    digest = hashlib.sha256()
    settings = [
        view.scope,
        [mapping.model_dump(mode="json") for mapping in view.connection.mappings],
    ]
    digest.update(json.dumps(settings, ensure_ascii=True).encode("ascii"))
    for folder, files in folders.items():
        digest.update(json.dumps([folder, sorted(files)], ensure_ascii=True).encode("ascii"))
    return digest.hexdigest()


def is_loopback_address(host: str) -> bool:
    if host.casefold() == "localhost":
        return True
    try:
        return ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def newest_backup(major: int | None, folder: Path | None = None) -> dict[str, Any]:
    """The newest file in JRiver's Library Backups folder on this computer (read-only)."""

    if folder is None:
        if major is None:
            return {"folder_found": False, "newest": None}
        folder = Path.home() / "Documents" / "JRiver" / f"Media Center {major}" / "Library Backups"
    newest: float | None = None
    try:
        with os.scandir(folder) as listing:
            for count, item in enumerate(listing):
                if count >= _BACKUP_LISTING_LIMIT:
                    break
                if item.is_file(follow_symlinks=False):
                    modified = item.stat(follow_symlinks=False).st_mtime
                    newest = modified if newest is None else max(newest, modified)
    except OSError:
        return {"folder_found": False, "newest": None}
    return {
        "folder_found": True,
        "newest": None if newest is None else datetime.fromtimestamp(newest, UTC).isoformat(),
    }


class _Address(Protocol):
    @property
    def url(self) -> str: ...


class PinnedView(Protocol):
    """A connection's address and the certificate the owner trusted for it (JRiver, Kodi)."""

    @property
    def connection(self) -> _Address: ...

    @property
    def pinned_sha256(self) -> str | None: ...


def certificate_document(view: PinnedView, now: datetime) -> dict[str, Any] | None:
    """An HTTPS address's certificate and whether it is trusted (``None`` for plain HTTP).
    Shared by JRiver's and Kodi's Tests (0.8.63)."""

    endpoint = parse_server_endpoint(
        view.connection.url, service="Media server", allow_base_path=True
    )
    if endpoint.scheme != "https":
        return None
    try:
        facts = read_certificate_facts(inspect_server_certificate(endpoint))
    except (ConnectionError, OSError, CertificateError):
        return {"status": "not_answering"}
    document: dict[str, Any] = {**facts.document(endpoint.host, now)}
    if view.pinned_sha256 is not None:
        trust = "trusted" if facts.sha256 == view.pinned_sha256 else "changed"
    elif system_trusts(endpoint):
        trust = "system"
    else:
        trust = "untrusted"
    document["trust"] = trust
    document["can_trust"] = trust in {"untrusted", "changed"} and facts.valid_at(now)
    document["status"] = (
        "expired" if now > facts.not_after else "not_yet_valid" if now < facts.not_before else trust
    )
    return document


def _suggest_for_roots(
    pairs: Sequence[tuple[str, str]], roots: Sequence[str]
) -> dict[str, str] | None:
    """A library folder and the same folder as JRiver names it: each sample's path below its
    library folder must end JRiver's path for the file (any case)."""

    votes: Counter[tuple[str, str]] = Counter()
    for local, server in pairs:
        local_path = absolute_media_server_path(local)
        for root in sorted(roots, key=len, reverse=True):
            root_path = absolute_media_server_path(root)
            if local_path is None or root_path is None:
                continue
            suffix = relative_media_server_parts(local_path, root_path)
            if not suffix:
                continue
            separator = "\\" if "\\" in server else "/"
            tail = separator + separator.join(suffix)
            if server.casefold().endswith(tail.casefold()) and len(server) > len(tail):
                votes[(str(root_path), server[: len(server) - len(tail)])] += 1
            break
    if not votes:
        return None
    (local_root, server_root), _count = votes.most_common(1)[0]
    return {"local_root": local_root, "server_root": server_root}


def suggest_for_roots(
    pairs: Sequence[tuple[str, str]], roots: Sequence[str]
) -> dict[str, str] | None:
    """A suggested mapping from sample files (0.8.63: shared with Kodi's Test)."""

    return _suggest_for_roots(pairs, roots)


def _suggest_mapping(pairs: Sequence[tuple[str, str]]) -> dict[str, str] | None:
    votes: Counter[tuple[str, str]] = Counter()
    for local, server in pairs:
        local_path: PurePath = (
            PureWindowsPath(local) if "\\" in local or ":" in local[:3] else PurePosixPath(local)
        )
        server_path: PurePath = (
            PureWindowsPath(server)
            if "\\" in server or ":" in server[:3]
            else PurePosixPath(server)
        )
        left, right = list(local_path.parts), list(server_path.parts)
        common = 0
        while (
            common < min(len(left), len(right)) - 1
            and left[-1 - common].casefold() == right[-1 - common].casefold()
        ):
            common += 1
        if common == 0:
            continue
        local_root = (
            str(PurePath(*left[: len(left) - common]))
            if "\\" not in local
            else str(PureWindowsPath(*left[: len(left) - common]))
        )
        server_root = str(type(server_path)(*right[: len(right) - common]))
        votes[(local_root, server_root)] += 1
    if not votes:
        return None
    (local_root, server_root), _count = votes.most_common(1)[0]
    if absolute_media_server_path(local_root) is None:
        return None
    return {"local_root": local_root, "server_root": server_root}


class JRiverLibrary:
    """The Test, the Check and the history copy over one follow-up engine's connection."""

    def __init__(
        self,
        follow_up: JRiverFollowUp,
        factory: sessionmaker[Session],
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        backup_folder: Path | None = None,
    ) -> None:
        self._follow_up = follow_up
        self._factory = factory
        self._clock = clock
        self._backup_folder = backup_folder

    # ---- the Test --------------------------------------------------------------------------
    def test_connection(self) -> dict[str, Any]:
        view = self._follow_up.view()
        if not view.connection.url:
            return {"status": "not_configured", "message": "Enter JRiver's server address."}
        endpoint = parse_server_endpoint(
            view.connection.url, service="JRiver", allow_base_path=True
        )
        result: dict[str, Any] = {"server": "jriver", "address": endpoint.base_url}
        notes: list[str] = []
        if endpoint.scheme == "http" and not is_loopback_address(endpoint.host):
            notes.append("The password travels unencrypted on your home network.")
        certificate = certificate_document(view, self._clock())
        if certificate is not None:
            result["certificate"] = certificate
            if certificate.get("status") not in {"trusted", "system"}:
                result["status"] = "certificate_" + str(certificate.get("status"))
                result["message"] = _certificate_message(certificate)
                result["notes"] = notes
                return result
        try:
            client = self._follow_up.client(view)
            alive = client.alive()
        except MediaServerRequestError as error:
            return {**result, "status": "not_answering", "message": _plain(error), "notes": notes}
        except ValueError as refusal:
            return {**result, "status": "not_configured", "message": str(refusal), "notes": notes}
        support = support_for(alive.version, alive.version_text)
        result["version"] = {
            **support.document(),
            "program": alive.program,
            "platform": alive.platform,
        }
        try:
            client.login()
        except MediaServerRequestError as error:
            return {
                **result,
                "status": "credential_rejected" if error.status == 401 else "not_answering",
                "message": _plain(error),
                "notes": notes,
            }
        result["suggested_mapping"] = self._discover(client, view)
        result["connection_read_only"] = client.read_only
        result["status"] = {"tested": "ok", "untested": "version_not_tested"}.get(
            support.state, "too_old"
        )
        result["message"] = _version_message(support.state, alive.version_text)
        if client.read_only:
            notes.append("This JRiver connection is read-only. Use a write user to send changes.")
        result["notes"] = notes
        return result

    def _still_on(self, view: JRiverSettings) -> bool:
        """0.9.10: whether Settings still name this address, and nobody switched the server off
        since the Test began (one that isn't on yet can be tested)."""

        try:
            now = self._follow_up.view().connection
        except (SQLAlchemyError, OSError, ValueError):
            return False
        return now.url == view.connection.url and (now.enabled or not view.connection.enabled)

    def _discover(self, client: JRiverClient, view: JRiverSettings) -> dict[str, Any] | None:
        pairs: list[tuple[str, str]] = []
        with self._factory() as session:
            paths = discovery_samples(session)
        seen: set[str] = set()
        for path in paths:
            local_path = absolute_media_server_path(path)
            if local_path is None:
                continue
            name = local_path.name
            if name.casefold() in seen or '"' in name:
                continue
            seen.add(name.casefold())
            if not self._still_on(view):
                break
            try:
                found = client.search(f"[Filename]={search_value(name)}")
            except (MediaServerRequestError, ValueError):
                continue
            matches = []
            for entry in found:
                remote = absolute_media_server_path(entry.filename)
                if remote is None:
                    continue
                expected = name.casefold() if isinstance(remote, PureWindowsPath) else name
                actual = (
                    remote.name.casefold() if isinstance(remote, PureWindowsPath) else remote.name
                )
                if actual == expected:
                    matches.append(entry)
            if len(matches) == 1:
                pairs.append((path, matches[0].filename))
            if len(pairs) >= _DISCOVERY_SAMPLES or len(seen) >= 3 * _DISCOVERY_SAMPLES:
                break
        with self._factory() as session:
            roots = [str(row[0]) for row in session.execute(text("SELECT path FROM scan_roots"))]
        suggestion = _suggest_for_roots(pairs, roots) or _suggest_mapping(pairs)
        if suggestion is None:
            return None
        return {**suggestion, "samples": len(pairs), "saved": False}

    # ---- the Check ---------------------------------------------------------------------------
    def check(
        self,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        view = self._follow_up.view()
        if not view.connection.enabled:
            return {"status": "disabled", "message": "JRiver Media Center is off in Settings."}
        try:
            client = self._follow_up.client(view)
            alive = client.alive()
            support = support_for(alive.version, alive.version_text)
            # JRiver gives this computer one token, and the probe's log-in without credentials
            # turns it anonymous (MC 34.0.71): a write session's next change would get 401. So
            # the probe goes first, while no send, Undo or repair of this process holds a write
            # session, and the Check's own log-in right after makes it a write user's again.
            with self._follow_up.locked():
                everyone = client.everyone_can_read()
                fields = client.fields()
        except MediaServerRequestError as error:
            return {"status": "not_answering", "message": _plain(error)}
        except ValueError as refusal:
            return {"status": "not_configured", "message": str(refusal)}
        saved = sorted(
            field.name
            for field in fields
            if field.saved_in_tags and field.name in MANAGED_TAG_FIELDS
        )
        unknown_flags = not any(field.saved_in_tags is not None for field in fields)
        folders = inventory_folders(self._factory, view.connection.mappings)
        counts = Counter[str]()
        broken: list[str] = []
        missing: list[str] = []
        stopped = False
        read = 0
        examined = 0
        total = sum(map(len, folders.values()))
        split_folders: set[int] = set()
        try:
            for index, folder in read_folders(
                client,
                view.connection.mappings,
                folders,
                is_cancelled=is_cancelled,
            ):
                read += int(folder.next_file is None)
                if folder.split:
                    split_folders.add(index)
                paths = (
                    folders[folder.local_folder]
                    if folder.examined_files is None
                    else folder.examined_files
                )
                local_files = {path.casefold(): path for path in paths}
                found: set[str] = set()
                for entry in folder.entries:
                    counts["entries"] += 1
                    local = local_path_for_server(entry.filename, view.connection.mappings)
                    if local is not None and local.casefold() in local_files:
                        counts["matched"] += 1
                        found.add(local.casefold())
                    elif local is None or not os.path.exists(local):
                        counts["broken_links"] += 1
                        if len(broken) < SAMPLE_LIMIT:
                            broken.append(local or entry.filename)
                    else:
                        counts["not_in_library"] += 1
                for key, path in local_files.items():
                    if key not in found:
                        counts["missing_in_jriver"] += 1
                        if len(missing) < SAMPLE_LIMIT:
                            missing.append(path)
                examined += len(paths)
                if progress is not None:
                    progress(examined, total, "Checking JRiver")
        except MediaServerRequestError as error:
            return {"status": "not_answering", "message": _plain(error), "folders_read": read}
        stopped = read < len(folders) and is_cancelled is not None and is_cancelled()
        endpoint = parse_server_endpoint(
            view.connection.url, service="JRiver", allow_base_path=True
        )
        backup = (
            newest_backup(None if alive.version is None else alive.version[0], self._backup_folder)
            if is_loopback_address(endpoint.host)
            else {"folder_found": False, "newest": None, "on_this_computer": False}
        )
        backup.setdefault("on_this_computer", is_loopback_address(endpoint.host))
        messages = self._messages(
            saved, unknown_flags, everyone, counts, support.state, client.read_only
        )
        if split_folders:
            messages["warnings"].append(_LIMITED_COVERAGE)
        latest_copy = self._follow_up.history.latest(view.scope)
        return {
            "status": "stopped" if stopped else "warning" if messages["warnings"] else "clear",
            "version": {**support.document(), "program": alive.program, "platform": alive.platform},
            "tag_writing": {
                "fields_saved_in_tags": saved,
                "field_flags_reported": not unknown_flags,
                "update_tags_when_info_changes": "not_readable",
                "where": "JRiver: Tools > Options > General > " + UPDATE_TAGS_OPTION,
            },
            "everyone_can_read": everyone,
            "connection_read_only": client.read_only,
            "coverage": "known_files_only" if split_folders else "mapped_folders",
            "counts": {
                "folders": len(folders),
                "folders_read": read,
                "entries": counts["entries"],
                "matched": counts["matched"],
                "broken_links": counts["broken_links"],
                "not_in_library": counts["not_in_library"],
                "missing_in_jriver": counts["missing_in_jriver"],
                "read_file_by_file": len(split_folders),
            },
            "samples": {"broken_links": broken, "missing_in_jriver": missing},
            "backup": backup,
            "history_copy": None
            if latest_copy is None
            else {
                "finished_at": None
                if latest_copy["finished_at"] is None
                else latest_copy["finished_at"].isoformat(),
                "entry_count": latest_copy["entry_count"],
            },
            "warnings": messages["warnings"],
            "notes": messages["notes"],
            "message": " ".join(messages["warnings"]) or f"{LABEL} matches BeatNeat's library.",
        }

    @staticmethod
    def _messages(
        saved: Sequence[str],
        unknown_flags: bool,
        everyone: bool | None,
        counts: Mapping[str, int],
        state: str,
        read_only: bool,
    ) -> dict[str, list[str]]:
        warnings: list[str] = []
        notes: list[str] = []
        if saved:
            fields = ", ".join(saved)
            warnings.append(
                f"JRiver saves {fields} in file tags, so an edit in JRiver rewrites your files. "
                'Take them out of "Save in file tags" in JRiver\'s Manage Library Fields, or '
                f'turn off "{UPDATE_TAGS_OPTION}". BeatNeat\'s own changes never make '
                "JRiver write tags."
            )
        if unknown_flags:
            notes.append("This JRiver version does not say which fields it saves in file tags.")
        notes.append(
            f'BeatNeat can\'t read "{UPDATE_TAGS_OPTION}" over Media Network. Check it in '
            "JRiver's Tools > Options > General."
        )
        if everyone:
            warnings.append(
                'JRiver\'s read-only "Everyone" access is on: anyone on your network can read '
                "your library list. Turn it off in JRiver's Media Network options."
            )
        if read_only:
            warnings.append(
                "This JRiver connection is read-only. Use a write user to send changes."
            )
        if counts.get("broken_links"):
            warnings.append(
                f"JRiver lists {counts['broken_links']:,} files that are no longer there. Keep "
                '"Fix broken links" off for the folders BeatNeat manages: BeatNeat '
                "points moved entries over with their history."
            )
        if state == "untested":
            warnings.append(
                "This JRiver version has not been tested with BeatNeat yet: changes to its "
                "library wait."
            )
        elif state == "too_old":
            warnings.append(
                'This JRiver build has no "don\'t touch the file" option: BeatNeat sends it '
                "no field changes. Update MC 34 to its newest build."
            )
        return {"warnings": warnings, "notes": notes}

    # ---- the history copy -------------------------------------------------------------------
    def copy_history(
        self,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
        checkpoint: Mapping[str, Any] | None = None,
        save_checkpoint: Callable[[Mapping[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        view = self._follow_up.view()
        if not view.connection.enabled:
            return {"status": "disabled"}
        store = self._follow_up.history
        folders = inventory_folders(self._factory, view.connection.mappings)
        manifest = _copy_manifest(view, folders)
        scope = view.scope
        sizes = [len(paths) for paths in folders.values()]
        total = sum(sizes)
        start = start_file = split_folders = 0
        if checkpoint is not None:
            copy_id = checkpoint.get("copy_id")
            start = checkpoint.get("next", -1)
            start_file = checkpoint.get("next_file", -1)
            split_folders = checkpoint.get("split_folders", -1)
            try:
                valid = (
                    checkpoint.get("manifest") == manifest
                    and isinstance(copy_id, str)
                    and type(start) is int
                    and type(start_file) is int
                    and type(split_folders) is int
                    and 0 <= start <= len(sizes)
                    and 0 <= start_file < (sizes[start] if start < len(sizes) else 1)
                    and 0 <= split_folders <= len(sizes)
                    and store.resumable(copy_id, "jriver", scope)
                )
            except ValueError:
                valid = False
            if not valid:
                return {
                    "status": "scope_changed",
                    "message": "The saved JRiver copy has a different scope or is closed. "
                    "Start a new copy to use the current folders.",
                }
        else:
            copy_id = None
        try:
            client = self._follow_up.client(view)
            client.alive()
        except MediaServerRequestError as error:
            return {"status": "not_answering", "message": _plain(error)}
        except ValueError as refusal:
            return {"status": "not_configured", "message": str(refusal)}
        if copy_id is None:
            # 0.8.64 (T1018): the copy names the library it is taken in.
            try:
                library = client.library()
            except MediaServerRequestError:
                library = None
            copy_id = store.begin(
                "jriver",
                scope,
                library=None if library is None or library.ambiguous else library.identity,
            )
        examined = sum(sizes[:start]) + start_file
        split_index = start if start_file else -1

        def save(next_folder: int, next_file: int) -> None:
            if save_checkpoint is not None:
                save_checkpoint(
                    {
                        "copy_id": copy_id,
                        "manifest": manifest,
                        "next": next_folder,
                        "next_file": next_file,
                        "split_folders": split_folders,
                    }
                )

        save(start, start_file)
        try:
            for index, folder in read_folders(
                client,
                view.connection.mappings,
                folders,
                start=start,
                start_file=start_file,
                is_cancelled=is_cancelled,
            ):
                rows = []
                for entry in folder.entries:
                    if entry.rating is None and entry.plays <= 0 and entry.last_played is None:
                        continue
                    local = local_path_for_server(entry.filename, view.connection.mappings)
                    if local is None:
                        continue
                    rows.append(
                        HistoryRow(
                            local_path=local,
                            server_path=entry.filename,
                            entry_key=str(entry.key),
                            rating=stars_to_points(entry.rating),
                            plays=entry.plays,
                            last_played=entry.last_played,
                        )
                    )
                store.add(copy_id, rows, scope=scope)
                if folder.split and index != split_index:
                    split_folders += 1
                    split_index = index
                if folder.next_file is None:
                    save(index + 1, 0)
                else:
                    save(index, folder.next_file)
                examined += (
                    len(folder.examined_files)
                    if folder.examined_files is not None
                    else sizes[index]
                )
                if progress is not None:
                    progress(examined, total, "Copying JRiver's ratings and plays")
        except MediaServerRequestError as error:
            store.finish(copy_id, "stopped", scope=scope)
            return {"status": "stopped", "reason": "not_answering", "message": _plain(error)}
        if is_cancelled is not None and is_cancelled():
            kept = store.finish(copy_id, "stopped", scope=scope)
            return {"status": "stopped", "copy_id": copy_id, "kept": kept}
        count = store.finish(copy_id, "completed", scope=scope)
        return {
            "status": "completed",
            "copy_id": copy_id,
            "entry_count": count,
            "folders": len(folders),
            "coverage": "known_files_only" if split_folders else "mapped_folders",
            "read_file_by_file": split_folders,
            "warnings": [_LIMITED_COVERAGE] if split_folders else [],
        }


def _plain(error: Exception) -> str:
    message = str(error)
    return message if message else "JRiver did not answer."


def _version_message(state: str, version: str) -> str:
    if state == "tested":
        return f"JRiver {version} answered and accepted the Media Network user."
    if state == "untested":
        return (
            f"JRiver {version} has not been tested with BeatNeat yet. Reads and the Check "
            "run; changes to its library wait."
        )
    return (
        f'JRiver {version or "this build"} has no "don\'t touch the file" option. BeatNeat '
        "only reads it and imports folders. Update MC 34 to its newest build."
    )


def _certificate_message(certificate: Mapping[str, Any]) -> str:
    status = certificate.get("status")
    if status == "untrusted":
        return (
            "JRiver uses a certificate no authority vouches for. Review its fingerprint, "
            "subject and dates, then choose Trust this certificate."
        )
    if status == "changed":
        return (
            "JRiver's certificate changed since you trusted it. Nothing is sent until you "
            "review and trust the new one."
        )
    if status == "expired":
        return "JRiver's certificate has expired. Renew it in JRiver, then test again."
    if status == "not_yet_valid":
        return "JRiver's certificate is not valid yet. Check the clock on both computers."
    return "JRiver did not complete a secure connection."
