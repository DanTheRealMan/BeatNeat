"""Kodi's playlist files follow changes (0.8.64, phase 2).

Kodi's remote control (JSON-RPC) edits only play queues, never saved playlists. Kodi's saved
music playlists are ``.m3u`` files in its userdata ``playlists/music`` folder, and its smart
playlists are ``.xsp`` rules beside them. So, when a device's **Kodi: Playlist folder** is set
and reachable from this computer, its ``.m3u`` and ``.m3u8`` files take part in "local playlist
files follow changes" (``application/playlist_file_updates``) with the same preview, backup,
journal and Undo or restore:

* **Kodi's path form.** An entry names a file as Kodi does, such as ``smb://nas/Music/A/01.mp3``
  on a TV box or ``D:\\Music\\A\\01.mp3`` for a Windows Kodi, and is read through the device's
  **Kodi: Folders** mapping (:class:`KodiPlaylistForm`). A rewritten entry keeps its form: the
  prefix as the entry spells it, its separators, and its spelling of the folders a change leaves
  alone; the bytes around it are kept exactly as ``domain/playlist_files`` keeps them.
* **Entries it does not change.** An entry with a user name or password in its address is never
  changed, printed or logged; an entry outside the device's folders is left alone. Either is
  reported when it may name a changed file, and the playlist is then left unchanged.
* **Which devices.** Each enabled device with mapped folders (:func:`kodi_playlist_sources`),
  when a change touches one of its mapped folders. Its folder is listed directly, once per
  review and without following a link (:func:`list_kodi_playlist_folder`): it is outside the
  library and outside the playlist index. A folder two devices share is read with the first
  one's mappings.
* **Blank or not reachable.** Nothing is read or written, and the review carries a plain line
  that says the device's playlist files weren't checked and why. It needs no confirmation: the
  change goes ahead and Kodi's playlists are left as they are.
* **Smart playlists are never edited.** Their ``path`` and ``filename`` rules are read
  (:func:`smart_playlist_rules`, no document type accepted) and a plain line names each smart
  playlist a rule of which names a moved file differently after the change, so the owner can
  change it in Kodi (:func:`smart_playlist_notes`).
"""

from __future__ import annotations

import errno
import os
import re
import stat
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final
from xml.etree.ElementTree import ParseError, TreeBuilder, XMLParser  # nosec B405

from beatneat.application.media_server_settings import (
    NetworkPathMapping,
    absolute_media_server_path,
    kodi_device_name,
    kodi_possessive,
    local_path_for_server,
    map_network_path,
    network_server_root,
    relative_media_server_parts,
)
from beatneat.domain.playlist_files import PLAYLIST_SUFFIXES, PlaylistFormatError

if TYPE_CHECKING:
    from beatneat.application.media_server_settings import KodiConnection

MAX_FORM_MAPPINGS: Final = 64
# Kodi's music playlist folder is flat and small; more names than this are not listed.
MAX_FOLDER_ENTRIES: Final = 10_000
SMART_PLAYLIST_SUFFIX: Final = ".xsp"
# Smart playlists are a few rules: these bound what one review reads of them.
MAX_SMART_PLAYLISTS: Final = 200
MAX_SMART_PLAYLIST_BYTES: Final = 256 * 1024
_DEVICE_LABEL_LENGTH: Final = 80
# ``scheme://user:password@host/...``: anything before an ``@`` in the address's authority.
_CREDENTIALS: Final = re.compile(r"\A([A-Za-z][A-Za-z0-9+.-]*://)([^/\\]*@)")
_WINDOWS_SEPARATORS: Final = re.compile(r"[\\/]")
_REPARSE_POINT: Final = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
# The errors that say the folder is not there or its computer does not answer: no such file or
# path, a device not ready, and Windows' network errors (bad network path or name, a dropped or
# timed-out connection, no route to the computer).
_UNREACHABLE_ERRNOS: Final = frozenset({errno.ENOENT, errno.EHOSTUNREACH, errno.ENETUNREACH})
_UNREACHABLE_WINERRORS: Final = frozenset(
    {2, 3, 21, 51, 53, 59, 64, 67, 121, 1203, 1222, 1231, 1232}
)
NOT_CHECKED: Final = "{possessive} playlist files weren't checked: {reason}"
BLANK_REASON: Final = "Kodi: Playlist folder is blank."


def has_credentials(line: str) -> bool:
    """Whether an entry's address carries a user name or password (``smb://user:pass@nas``)."""

    return _CREDENTIALS.match(line) is not None


def _without_credentials(line: str) -> str:
    return _CREDENTIALS.sub(lambda match: match.group(1), line, count=1)


def _path_key(path: PurePath | str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _file_name(line: str) -> str:
    return _WINDOWS_SEPARATORS.split(line.rstrip("/\\"))[-1].casefold()


@dataclass(frozen=True, slots=True)
class _LineMatch:
    """How an entry spells a mapped file: the mapping, its prefix and its own parts."""

    mapping: NetworkPathMapping
    depth: int
    prefix: str
    parts: tuple[str, ...]
    separator: str


@dataclass(frozen=True, slots=True)
class KodiPlaylistForm:
    """Kodi's path form for one device: its label and its folder mappings, journaled with each
    edit so that a check, a recovery or an Undo reads the entries exactly as the preview did."""

    device: str
    mappings: tuple[NetworkPathMapping, ...]

    def __post_init__(self) -> None:
        if (
            not self.device
            or len(self.device) > _DEVICE_LABEL_LENGTH
            or not self.device.isprintable()
            or not 1 <= len(self.mappings) <= MAX_FORM_MAPPINGS
            or not all(isinstance(mapping, NetworkPathMapping) for mapping in self.mappings)
        ):
            raise ValueError("A Kodi playlist form needs a device and its folder mappings.")

    @property
    def name(self) -> str:
        """0.8.64: the device's own name ("Living room"), also for a form journaled by 0.8.63
        ("Kodi (Living room)"); "Kodi" for an unnamed device."""

        return kodi_device_name(self.device)

    @property
    def possessive(self) -> str:
        """0.8.64: "Living room's", never "Kodi (Living room)'s"."""

        return kodi_possessive(self.device)

    # ---- reading ---------------------------------------------------------------------------
    def local_path(self, line: str) -> Path | None:
        if not line or has_credentials(line):
            return None
        local = local_path_for_server(line, self.mappings)
        return None if local is None else Path(local)

    def unsupported(self, line: str, keys: Collection[str], names: Collection[str]) -> str | None:
        if has_credentials(line):
            local = local_path_for_server(_without_credentials(line), self.mappings)
            if (local is not None and _path_key(local) in keys) or _file_name(line) in names:
                # Never the entry itself: it holds the password.
                return (
                    f"An entry names {self.possessive} server with a user name or password. "
                    "BeatNeat never changes, shows or logs such an entry: change it in Kodi."
                )
            return None
        if self.local_path(line) is None and _file_name(line) in names:
            return (
                f"An entry outside {self.possessive} folders may name the changed file. Map its "
                "folder with the Kodi row's Folders…, or change it in Kodi."
            )
        return None

    def refusal(self, line: str) -> str | None:
        if has_credentials(line):
            # Its backup would copy the password into BeatNeat's recovery folder.
            return (
                f"The playlist holds an entry that names {self.possessive} server with a user "
                "name or password, so BeatNeat leaves the whole playlist unchanged and "
                "never copies it: change that entry in Kodi."
            )
        return None

    # ---- writing ---------------------------------------------------------------------------
    def spell(self, line: str, source: Path, target: Path) -> str:
        match = self._line_match(line)
        if match is None:
            # The entry names the file, but not in a spelling that can be kept exactly.
            raise PlaylistFormatError(
                f"An entry's spelling of {self.possessive} folder can't be kept for the new "
                "location. Change it in Kodi."
            )
        covering = _suffix(target, match.mapping.local_root)
        if covering is not None:
            mapping, parts, prefix, separator = (
                match.mapping,
                covering,
                match.prefix,
                match.separator,
            )
            # The entry's own spelling of the folders the change leaves alone.
            before = _suffix(source, mapping.local_root) or ()
            kept: list[str] = []
            for own, old, new in zip(match.parts, before, parts, strict=False):
                if new != old or own.casefold() != old.casefold():
                    break
                kept.append(own)
            parts = (*kept, *parts[len(kept) :])
        else:
            found = self._target_mapping(target)
            if found is None:
                raise PlaylistFormatError(
                    f"The new location is outside {self.possessive} folders. Map it with the "
                    "Kodi row's Folders…, or change the entry in Kodi."
                )
            mapping, parts = found
            prefix, separator = _root_prefix(mapping, match.separator)
        result = prefix + separator.join(parts)
        if (
            any(character in result for character in "\r\n\x00")
            or has_credentials(result)
            or (spelled := self.local_path(result)) is None
            or _path_key(spelled) != _path_key(target)
        ):
            raise PlaylistFormatError(
                f"The new location has no exact form in {self.possessive} folders."
            )
        return result

    def _line_match(self, line: str) -> _LineMatch | None:
        """The most specific mapping the entry names, as :func:`local_path_for_server` picks it."""

        best: _LineMatch | None = None
        tie = False
        for mapping in self.mappings:
            found = _line_parts(line, mapping)
            if found is None:
                continue
            if best is None or found.depth > best.depth:
                best, tie = found, False
            elif found.depth == best.depth:
                tie = True
        return None if tie else best

    def _target_mapping(self, target: Path) -> tuple[NetworkPathMapping, tuple[str, ...]] | None:
        best: tuple[int, NetworkPathMapping, tuple[str, ...]] | None = None
        tie = False
        for mapping in self.mappings:
            parts = _suffix(target, mapping.local_root)
            root = absolute_media_server_path(mapping.local_root)
            if parts is None or root is None:
                continue
            depth = len(root.parts)
            if best is None or depth > best[0]:
                best, tie = (depth, mapping, parts), False
            elif depth == best[0]:
                tie = True
        return None if best is None or tie else (best[1], best[2])

    # ---- the journal -----------------------------------------------------------------------
    def document(self) -> dict[str, object]:
        return {
            "device": self.device,
            "mappings": [
                {"local_root": mapping.local_root, "server_root": mapping.server_root}
                for mapping in self.mappings
            ],
        }

    @classmethod
    def from_document(cls, value: object) -> KodiPlaylistForm:
        if not isinstance(value, Mapping) or set(value) != {"device", "mappings"}:
            raise ValueError("Invalid Kodi playlist form.")
        device, mappings = value["device"], value["mappings"]
        if not isinstance(device, str) or not isinstance(mappings, list):
            raise ValueError("Invalid Kodi playlist form.")
        if len(mappings) > MAX_FORM_MAPPINGS:
            raise ValueError("Invalid Kodi playlist form.")
        return cls(device, tuple(NetworkPathMapping.model_validate(item) for item in mappings))


def kodi_form_for(label: str, mappings: Sequence[NetworkPathMapping]) -> KodiPlaylistForm | None:
    """A device's form (None: the device maps no folder, so no entry can be read)."""

    if not mappings or len(mappings) > MAX_FORM_MAPPINGS:
        return None
    return KodiPlaylistForm(label[:_DEVICE_LABEL_LENGTH], tuple(mappings))


# ---- the devices' playlist folders ---------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class KodiPlaylistSource:
    """One enabled Kodi device's playlists for a review: its form and its **Kodi: Playlist
    folder** (None: blank, so they are only reported)."""

    form: KodiPlaylistForm
    folder: Path | None

    @property
    def device(self) -> str:
        return self.form.device

    @property
    def name(self) -> str:
        """The device's own name, as messages say it (0.8.64)."""

        return self.form.name

    def covers(self, paths: Iterable[Path]) -> bool:
        """Whether a change to ``paths`` touches this device: one is in its mapped folders."""

        return any(map_network_path(str(path), self.form.mappings) is not None for path in paths)

    def not_checked(self, reason: str) -> str:
        """The plain line that says this device's playlist files weren't checked, and why."""

        return NOT_CHECKED.format(possessive=kodi_possessive(self.device), reason=reason)


def kodi_playlist_sources(settings: object) -> tuple[KodiPlaylistSource, ...]:
    """The enabled Kodi devices with mapped folders, in Settings order (``settings`` is a
    ``UserSettings``; anything else has no devices)."""

    sources: list[KodiPlaylistSource] = []
    for device in getattr(settings, "media_server_kodi", ()):
        if not getattr(device, "enabled", False):
            continue
        form = kodi_form_for(device.label, device.mappings)
        if form is not None:
            folder = device.playlist_folder
            sources.append(KodiPlaylistSource(form, Path(folder) if folder else None))
    return tuple(sources)


class KodiFolderUnavailable(Exception):
    """A playlist folder that is not read: ``state`` names why, ``reason`` says it plainly.

    ``unreachable`` only when the folder is known not to be there or its computer does not
    answer; ``refused`` when BeatNeat may not read it; ``unknown`` when it can't tell; and
    ``not_folder``, ``link`` or ``too_many``."""

    def __init__(self, state: str, reason: str) -> None:
        super().__init__(reason)
        self.state = state
        self.reason = reason


@dataclass(frozen=True, slots=True)
class KodiFolderListing:
    """The playlist files directly in a Kodi playlist folder, in name order."""

    playlists: tuple[Path, ...]
    smart_playlists: tuple[Path, ...]


def list_kodi_playlist_folder(folder: Path) -> KodiFolderListing:
    """List ``folder`` once, without following a link; :class:`KodiFolderUnavailable` when it
    is not listed."""

    from beatneat.application.metadata_mutation import (
        MetadataMutationError,
        _assert_no_reparse_components,
    )

    try:
        info = folder.lstat()
    except OSError as error:
        raise _unavailable(error) from None
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE_POINT:
        raise _link()
    if not stat.S_ISDIR(info.st_mode):
        raise KodiFolderUnavailable("not_folder", "its playlist folder isn't a folder.")
    try:
        _assert_no_reparse_components(folder)
    except MetadataMutationError:
        raise _link() from None
    except OSError as error:
        raise _unavailable(error) from None
    playlists: list[Path] = []
    smart: list[Path] = []
    try:
        with os.scandir(folder) as entries:
            for count, entry in enumerate(entries, start=1):
                if count > MAX_FOLDER_ENTRIES:
                    raise KodiFolderUnavailable(
                        "too_many",
                        f"its playlist folder holds more than {MAX_FOLDER_ENTRIES:,} files.",
                    )
                suffix = Path(entry.name).suffix.casefold()
                if suffix not in PLAYLIST_SUFFIXES and suffix != SMART_PLAYLIST_SUFFIX:
                    continue
                if not entry.is_file(follow_symlinks=False) or _is_link(entry):
                    continue
                (smart if suffix == SMART_PLAYLIST_SUFFIX else playlists).append(
                    folder / entry.name
                )
    except OSError as error:
        raise _unavailable(error) from None
    return KodiFolderListing(tuple(sorted(playlists)), tuple(sorted(smart)))


def _is_link(entry: os.DirEntry[str]) -> bool:
    if entry.is_symlink() or entry.is_junction():
        return True
    if os.name != "nt":
        return False
    return bool(entry.stat(follow_symlinks=False).st_file_attributes & _REPARSE_POINT)


def _link() -> KodiFolderUnavailable:
    return KodiFolderUnavailable(
        "link", "its playlist folder is reached through a link, which BeatNeat doesn't follow."
    )


def _unavailable(error: OSError) -> KodiFolderUnavailable:
    if isinstance(error, PermissionError):
        return KodiFolderUnavailable("refused", "BeatNeat may not read its playlist folder.")
    if isinstance(error, NotADirectoryError):
        return KodiFolderUnavailable("not_folder", "its playlist folder isn't a folder.")
    if (
        getattr(error, "winerror", None) in _UNREACHABLE_WINERRORS
        or error.errno in _UNREACHABLE_ERRNOS
    ):
        return KodiFolderUnavailable(
            "unreachable", "its playlist folder can't be reached from this computer."
        )
    return KodiFolderUnavailable("unknown", "BeatNeat couldn't read its playlist folder.")


# ---- Kodi's Check ------------------------------------------------------------------------------
def playlist_folder_check(device: KodiConnection) -> dict[str, Any]:
    """What Kodi's Check says of one device's playlist folder: whether it is set, reachable and
    has playlists. It lists the folder once and reads no playlist. ``state`` is ``not_set``,
    ``reachable`` or why it was not listed (:class:`KodiFolderUnavailable`); it is
    ``unreachable`` only when that is known, never for what BeatNeat can't tell."""

    label, possessive, folder = device.label, device.possessive, device.playlist_folder
    result: dict[str, Any] = {"folder": folder, "playlists": None, "smart_playlists": None}
    if not folder:
        return {
            **result,
            "state": "not_set",
            # 0.8.64: "Test Kodi: Playlist folder is blank", never "Kodi (Test Kodi): Kodi:
            # Playlist folder ...".
            "message": f"{label}: Playlist folder is blank, so its playlist files are only "
            "reported.",
        }
    try:
        listing = list_kodi_playlist_folder(Path(folder))
    except KodiFolderUnavailable as unavailable:
        messages = {
            "unreachable": f"{possessive} playlist folder can't be reached from this computer.",
            "refused": (
                f"BeatNeat may not read {possessive} playlist folder, so it can't tell whether "
                "it has playlists."
            ),
            "not_folder": f"{possessive} playlist folder isn't a folder.",
            "link": (
                f"{possessive} playlist folder is reached through a link, which BeatNeat "
                "doesn't follow."
            ),
            "too_many": (
                f"{possessive} playlist folder holds more than {MAX_FOLDER_ENTRIES:,} files, so "
                "it isn't read."
            ),
        }
        message = messages.get(
            unavailable.state,
            f"BeatNeat couldn't tell whether {possessive} playlist folder can be read or has "
            "playlists.",
        )
        return {**result, "state": unavailable.state, "message": message}
    playlists, smart = len(listing.playlists), len(listing.smart_playlists)
    counted = [
        f"{count:,} {noun}{'' if count == 1 else 's'}"
        for count, noun in ((playlists, "playlist"), (smart, "smart playlist"))
        if count
    ]
    has = " and ".join(counted) if counted else "no playlists"
    return {
        **result,
        "state": "reachable",
        "playlists": playlists,
        "smart_playlists": smart,
        "message": f"{possessive} playlist folder is reachable and has {has}.",
    }


# ---- smart playlists -----------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class SmartRule:
    """One ``path`` or ``filename`` rule of a smart playlist: its operator and values."""

    field: str
    operator: str
    values: tuple[str, ...]

    def names(self, kodi_path: str) -> bool:
        """Whether a value names the file Kodi knows by ``kodi_path`` (any operator, a negated
        one included, read for the folder or file name it names; case and separators aside)."""

        text = kodi_path.replace("\\", "/").casefold()
        folder, _slash, name = text.rpartition("/")
        subject = folder + "/" if self.field == "path" else name
        for raw in self.values:
            value = raw.strip().replace("\\", "/").casefold()
            if not value:
                continue
            if self.operator in {"is", "isnot"}:
                found = subject.rstrip("/") == value.rstrip("/")
            elif self.operator == "startswith":
                found = subject.startswith(value)
            elif self.operator == "endswith":
                found = subject.rstrip("/").endswith(value.rstrip("/"))
            else:  # contains, doesnotcontain and any other operator: the value appears
                found = value in subject
            if found:
                return True
        return False


class SmartPlaylistUnreadable(ValueError):
    """A smart playlist that is not plain XML BeatNeat reads safely."""


class _NoDocumentType(TreeBuilder):
    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        # Called after the input is decoded and before any declaration is interpreted.
        raise SmartPlaylistUnreadable("A smart playlist may not declare a document type.")


def smart_playlist_rules(data: bytes) -> tuple[SmartRule, ...]:
    """The ``path`` and ``filename`` rules of a smart playlist, in either of Kodi's forms (the
    values in ``<value>`` elements, or the rule's own text); no document type is accepted."""

    try:
        # The target refuses any document type while the input is decoded.
        parser = XMLParser(target=_NoDocumentType())  # nosec B314
        parser.feed(data)
        root = parser.close()
    except ParseError:
        raise SmartPlaylistUnreadable("The smart playlist is not well-formed XML.") from None
    if root.tag != "smartplaylist":
        raise SmartPlaylistUnreadable("The file is not a Kodi smart playlist.")
    rules: list[SmartRule] = []
    for rule in root.iter("rule"):
        field = (rule.get("field") or "").strip().casefold()
        if field not in {"path", "filename"}:
            continue
        values = tuple(value.text or "" for value in rule.iter("value"))
        rules.append(
            SmartRule(
                field,
                (rule.get("operator") or "").strip().casefold(),
                values or ((rule.text or ""),),
            )
        )
    return tuple(rules)


def smart_playlist_notes(
    source: KodiPlaylistSource,
    smart_playlists: Iterable[Path],
    changes: Mapping[Path, Path | None],
) -> list[tuple[Path, str]]:
    """A plain line for each smart playlist a rule of which names a moved file differently
    after the change (a file it gains or loses). Smart playlists are read, never edited; a
    removed file with no kept copy drops out of them by itself, so it is not reported."""

    from beatneat.application.companion_files import CompanionFileError
    from beatneat.application.metadata_mutation import MetadataMutationError
    from beatneat.application.plex_nfo_planning import read_sidecar_file

    unreadable = (CompanionFileError, MetadataMutationError, OSError, SmartPlaylistUnreadable)
    moves = [
        (source_path, old, map_network_path(str(target), source.form.mappings))
        for source_path, target in changes.items()
        if target is not None
        and (old := map_network_path(str(source_path), source.form.mappings)) is not None
    ]
    notes: list[tuple[Path, str]] = []
    if not moves:
        return notes
    for count, path in enumerate(smart_playlists):
        if count >= MAX_SMART_PLAYLISTS:
            notes.append(
                (
                    source.folder or path.parent,
                    f"{source.name}: only the first {MAX_SMART_PLAYLISTS:,} smart playlists "
                    "were checked.",
                )
            )
            break
        try:
            _snapshot, data = read_sidecar_file(path, maximum_bytes=MAX_SMART_PLAYLIST_BYTES)
            rules = smart_playlist_rules(data)
        except unreadable:
            # The plain line is the reason; nothing from the file is shown.
            notes.append(
                (
                    path,
                    f"{source.name}: the smart playlist {path.name} couldn't be read, so its "
                    "rules weren't checked. BeatNeat never edits smart playlists.",
                )
            )
            continue
        named = [
            (rule.field, moved)
            for moved, old, new in moves
            for rule in rules
            if rule.names(old) != (new is not None and rule.names(new))
        ]
        if not named:
            continue
        fields = sorted({field for field, _moved in named})
        files = sorted({moved.name for _field, moved in named})
        which = (
            f"a file this change moves ({files[0]})"
            if len(files) == 1
            else f"{len(files):,} files this change moves, such as {files[0]}"
        )
        notes.append(
            (
                path,
                f"{source.name}: the smart playlist {path.name} has a "
                f"{' and a '.join(fields)} rule that names {which}. BeatNeat never edits "
                "smart playlists: change the rule in Kodi.",
            )
        )
    return notes


def _suffix(path: PurePath, root_text: str) -> tuple[str, ...] | None:
    root = absolute_media_server_path(root_text)
    parsed = absolute_media_server_path(str(path))
    if root is None or parsed is None:
        return None
    return relative_media_server_parts(parsed, root)


def _line_parts(line: str, mapping: NetworkPathMapping) -> _LineMatch | None:
    network = network_server_root(mapping.server_root)
    if network is not None:
        start = len(network) + 1
        if line[:start].casefold() != (network + "/").casefold():
            return None
        parts = tuple(line[start:].split("/"))
        if any(part in {"", ".", ".."} for part in parts):
            return None
        return _LineMatch(mapping, network.count("/"), line[:start], parts, "/")
    root = absolute_media_server_path(mapping.server_root)
    parsed = absolute_media_server_path(line)
    suffix = None if root is None or parsed is None else relative_media_server_parts(parsed, root)
    if root is None or not suffix:
        return None
    windows = isinstance(root, PureWindowsPath)
    separators = "\\/" if windows else "/"
    positions = [index for index, character in enumerate(line) if character in separators]
    if len(positions) < len(suffix):
        return None
    start = positions[-len(suffix)] + 1
    parts = tuple(_WINDOWS_SEPARATORS.split(line[start:]) if windows else line[start:].split("/"))
    same = (
        tuple(part.casefold() for part in parts) == tuple(part.casefold() for part in suffix)
        if windows
        else parts == suffix
    )
    if not same:
        return None
    separator = "\\" if windows and line.rfind("\\") > line.rfind("/") else "/"
    return _LineMatch(mapping, len(root.parts), line[:start], parts, separator)


def _root_prefix(mapping: NetworkPathMapping, separator: str | None) -> tuple[str, str]:
    network = network_server_root(mapping.server_root)
    if network is not None:
        return network + "/", "/"
    root = absolute_media_server_path(mapping.server_root)
    if isinstance(root, PurePosixPath):
        text = str(root)
        return (text if text.endswith("/") else text + "/"), "/"
    text = str(root)
    if not text.endswith("\\"):
        text += "\\"
    # A drive path keeps the separator the entry used; a network share keeps its backslashes.
    if separator == "/" and not text.startswith("\\\\"):
        return text.replace("\\", "/"), "/"
    return text, "\\"


__all__ = [
    "BLANK_REASON",
    "MAX_FOLDER_ENTRIES",
    "MAX_FORM_MAPPINGS",
    "MAX_SMART_PLAYLISTS",
    "MAX_SMART_PLAYLIST_BYTES",
    "SMART_PLAYLIST_SUFFIX",
    "KodiFolderListing",
    "KodiFolderUnavailable",
    "KodiPlaylistForm",
    "KodiPlaylistSource",
    "SmartPlaylistUnreadable",
    "SmartRule",
    "has_credentials",
    "kodi_form_for",
    "kodi_playlist_sources",
    "list_kodi_playlist_folder",
    "playlist_folder_check",
    "smart_playlist_notes",
    "smart_playlist_rules",
]
