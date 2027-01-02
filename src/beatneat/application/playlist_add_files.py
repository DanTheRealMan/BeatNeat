"""Add lines without re-encoding or reordering the old part of an M3U8."""

from __future__ import annotations

import os
from pathlib import Path

from beatneat.application.companion_files import path_present
from beatneat.application.kodi_playlists import has_credentials
from beatneat.application.media_server_settings import _longest_mapping, absolute_media_server_path
from beatneat.application.metadata_mutation import _assert_no_reparse_components
from beatneat.application.playlist_additions import Blocked, FileWriter, Target, changed
from beatneat.application.playlist_copies import (
    _copy_path,
    _kodi_device,
    _kodi_spelling,
    _navidrome_folder,
    _same_line,
)
from beatneat.application.playlist_copy_state import CopiesStore
from beatneat.application.playlist_export import Spelling, beside_the_playlist, same_paths
from beatneat.application.playlist_file_writer import (
    PlaylistFileRefused,
    PlaylistFiles,
    playlist_file_owner,
    require_no_open_change,
)
from beatneat.application.playlist_recipe_files import MAX_PLAYLIST_FILE_BYTES, PlaylistFilePlan
from beatneat.application.plex_nfo_planning import read_sidecar_file
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.newer_playlist_changes import saved_elsewhere
from beatneat.db.playlist_additions import Document, Entries, digest
from beatneat.db.plex_nfo_repository import playlist_file_heads
from beatneat.domain.playlist_files import playlist_entry_lines
from beatneat.ui import messages_playlist_additions as words


class FilePlaylists(FileWriter):
    def __init__(self, files: PlaylistFiles, request: Document) -> None:
        self.files = files
        self.program = request["program"]
        settings = files.use.settings()
        self.spell: Spelling = same_paths
        self.place = ""
        if self.program == "kodi":
            device = _kodi_device(settings.media_server_kodi, request.get("device"))
            self.folder = Path(device.playlist_folder)
            self.spell = _kodi_spelling(device)
            self.place = device.label
        elif self.program == "navidrome":
            server = settings.media_server_navidrome
            if not server.enabled or not server.mappings:
                raise changed()
            mapping = _navidrome_folder(server.mappings, request.get("folder"), [])
            self.folder = Path(mapping.local_root)
            self.place = "Navidrome"
            beside = beside_the_playlist(str(self.folder / "list.m3u8"), mapping.local_root)

            def spell(path: str) -> str | None:
                match = _longest_mapping(path, server.mappings)
                return beside(path) if match and match[0] == mapping else None

            self.spell = spell
        else:
            self.folder = Path(request["folder"])
        if absolute_media_server_path(str(self.folder)) is None:
            raise changed()
        _assert_no_reparse_components(self.folder)
        if not self.folder.is_dir():
            raise changed()
        self.scope = digest(dict(program=self.program, folder=str(self.folder), device=self.place))
        self.data = b""
        self.lines: list[str] = []
        self.made: PlaylistFilePlan | None = None
        self.wanted = request.get("playlist_id") or request.get("name")
        # The copies that BeatNeat renews every night. Another change would end that. The file of a
        # saved rule ends in .m3u and isn't listed here.
        self.nightly = {
            normalize_path(str(tick.copy["path"]))
            for tick in CopiesStore(files.factory).load().ticked.values()
            if tick.copy.get("path")
        }

    def _path(self, key: str) -> Path:
        try:
            return _copy_path(self.folder, key, key)
        except PlaylistFileRefused:  # no file can have this name
            raise Blocked("blocked", words.ADD_CHOOSE()) from None

    def _read(self, key: str) -> tuple[str, str]:
        path = self._path(key)
        require_no_open_change(self.files.factory, path, key)
        heads = playlist_file_heads(self.files.factory, target=path, limit=1)
        if not heads:
            raise changed()
        head = heads[0]
        prior = PlaylistFilePlan.deserialize(head.plan_document)
        if prior.target != path or (prior.place and prior.place != self.place):
            raise changed()
        last = self.files.transactions._last_written(prior)
        if last is None:
            raise changed()
        snapshot, data = read_sidecar_file(path, maximum_bytes=MAX_PLAYLIST_FILE_BYTES)
        written, at = last
        now = snapshot.identity.sha256_hex
        self._as_written = written == snapshot
        # BeatNeat's own Rename of a song in the list is no other hand.
        if (
            not self.inbox_undo
            and not self._as_written
            and saved_elsewhere(self.files.factory, path, written.identity.sha256_hex, at, now)
            is not None
        ):
            raise changed()
        entries = playlist_entry_lines(path, data)
        self.lines = [line for _, line in entries]
        self._line_numbers = [number for number, _ in entries]
        if any(has_credentials(line.strip()) for line in self.lines):
            raise changed()
        self.data = data
        self._read_digest = now
        self._latest = head.operation_id
        return head.operation_id, now

    def previewed_lines(self, plan: Document) -> tuple[Path, str, set[int]]:
        """File, exact reading and one-based lines this Undo proposes to remove."""
        return (
            self._path(plan["key"]),
            self._read_digest,
            {self._line_numbers[int(index)] for index in plan["remove"]},
        )

    def playlists(self) -> list[Target]:
        if self.wanted:
            path = self._path(self.wanted)
            paths = [path] if path_present(path) else []
        else:
            paths = [p for p in self.folder.iterdir() if p.suffix.lower() == ".m3u8"]
        rows = []
        for path in paths:
            try:
                self._read(path.stem)
            except Exception:
                rows.append(Target(path.stem, path.stem, None, ours=False))
            else:
                kept = normalize_path(str(path)) in self.nightly
                rows.append(Target(path.stem, path.stem, len(self.lines), kept=kept))
        return rows

    def _item(self, line: str) -> str:
        if self.program == "file":
            line = os.path.normpath(self.folder / line.strip().replace("\\", "/"))
        return _same_line(line)

    def read(self, key: str) -> Entries:
        self._read(key)
        return [(str(n), self._item(line)) for n, line in enumerate(self.lines)]

    def resolve(self, paths: list[str]) -> dict[str, str]:
        self.spelling: dict[str, str] = {}
        found = {}
        for path in paths:
            line = self.spell(path)
            if (
                line
                and line.strip() == line
                and not line.startswith("#")
                and not has_credentials(line)
                and Path(path).is_file()
            ):
                item = self._item(line)
                self.spelling.setdefault(item, line)
                found[path] = item
        return found

    def original(self, addition: str) -> bool:
        return self._latest == addition and self._as_written

    def prepare(self, plan: Document) -> None:
        key = plan["key"] or plan["name"]
        path = self._path(key)
        if plan.get("inbox"):
            # Keep the other lines byte-for-byte, including comments and line endings.
            import codecs

            drop = set(plan["remove"])
            lines = playlist_entry_lines(path, self.data)
            numbers = {line for i, (line, _) in enumerate(lines) if str(i) in drop}
            if len(numbers) != len(drop):
                raise changed()
            bom = codecs.BOM_UTF8 if self.data.startswith(codecs.BOM_UTF8) else b""
            self.data = bom + b"".join(
                raw
                for n, raw in enumerate(self.data[len(bom) :].splitlines(keepends=True), 1)
                if n not in numbers
            )
            keep = [line for n, line in lines if n not in numbers]
            self.made = self.files.plan(
                path,
                self.data,
                keep,
                recipe_id=playlist_file_owner("addition", self.scope, key),
                purpose="arrange",
                playlist=f"file:{path}",
                name=key,
                copy_name=None,
                place=self.place,
            )
            existing = self.made.existing
            if existing is None or existing.identity.sha256_hex != self._read_digest:
                raise changed()
            plan["proof"] = self.made.serialize()
            return
        if plan.get("undo_of"):
            operation, proof = self._read(key)
            if operation != plan["undo_of"] or not self._as_written:
                raise changed()
            plan["proof"] = proof
            return
        old = self.data
        ending = b"\r\n" if b"\r\n" in old else b"\n"
        if not old:
            old = b"#EXTM3U" + ending
        elif not old.endswith((b"\r", b"\n")):
            old += ending
        extra = [self.spelling[item] for item in plan["items"]]
        self.data = old + b"".join(line.encode() + ending for line in extra)
        self.made = self.files.plan(
            path,
            self.data,
            [*self.lines, *extra],
            recipe_id=playlist_file_owner("addition", self.scope, key),
            purpose="arrange" if plan["key"] else "new",
            playlist=f"file:{path}",
            name=key,
            copy_name=None if plan["key"] else key,
            place=self.place,
        )
        existing = self.made.existing
        if plan["key"] and (existing is None or existing.identity.sha256_hex != self._read_digest):
            raise changed()
        plan["proof"] = self.made.serialize()

    def publish(self, plan: Document, operation: str) -> str:
        if plan.get("undo_of") and not plan.get("inbox"):
            self.files.undo(plan["undo_of"])
        elif self.made is not None and self.made.serialize() == plan["proof"]:
            from beatneat.application.inbox_rules import check_running_permission

            self.files.write(self.made, self.data, operation, check_running_permission)
        else:
            raise changed()
        return str(plan["name"])

    def taken_back(self, addition: str) -> bool:
        """The Playlists page has the Undo of this file change, too."""
        events = self.files.transactions.store.transaction(addition)
        return bool(events) and events[-1].phase == "UNDONE"

    def outcome(self, plan: Document, operation: str) -> tuple[str, str]:
        key = plan["name"]
        undo = plan.get("undo_of")
        events = self.files.transactions.store.transaction(
            operation if plan.get("inbox") else undo or operation
        )
        if not events:
            return key, "unchanged"
        phase = events[-1].phase
        if plan.get("inbox") and phase == "COMMITTED":
            if self._read(key)[0] != operation:
                raise changed()
            return key, "undone"
        if undo and phase == "UNDONE":
            return key, "undone"
        if not undo and phase == "COMMITTED":
            if self._read(key)[0] != operation:
                raise changed()
            return key, "added"
        if phase in {"ABORTED", "UNDO_ABORTED", "PREVIEWED", "COMMITTED"}:
            return key, "unchanged"
        raise changed()

    def create(self, name: str) -> str:
        raise changed()

    def append(self, key: str, items: list[str]) -> None:
        raise changed()

    def remove(self, key: str, entries: Entries) -> None:
        raise changed()
