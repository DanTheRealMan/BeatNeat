"""Machine-local media server settings and lexical library path mapping."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Annotated, Any, Literal, Self
from unicodedata import category

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_serializer,
    model_validator,
)

from beatneat.providers.media_server_navidrome import NavidromeScanTarget
from beatneat.providers.server_endpoint import parse_server_endpoint

if TYPE_CHECKING:
    from beatneat.application.mutation_plan import MutationManifest

_WINDOWS_DRIVE = re.compile(r"[A-Za-z]:")
_WINDOWS_NAME_CHARACTERS = frozenset('<>:"|?*')


@lru_cache(maxsize=512)
def _safe_windows_component(part: str) -> bool:
    return (
        bool(part)
        and not part.endswith((" ", "."))
        and not _WINDOWS_NAME_CHARACTERS.intersection(part)
        and not PureWindowsPath(part).is_reserved()
    )


def absolute_media_server_path(value: str) -> PurePath | None:
    """Parse a safe absolute path without reading the filesystem."""

    # Joiners and space separators are legal inside a name. Keep rejecting
    # controls, direction overrides, surrogates and line separators.
    if not value.isprintable() and any(
        not c.isprintable() and c not in "\u200c\u200d" and category(c) != "Zs" for c in value
    ):
        return None
    windows_form = value.replace("/", "\\")
    if windows_form.startswith(("\\\\?\\", "\\\\.\\")):
        return None
    windows = PureWindowsPath(windows_form)
    if windows.is_absolute():
        pieces = windows_form.split("\\")
        if windows.drive.startswith("\\\\"):
            # Server and share are part of pathlib's anchor, outside the relative pieces.
            if not all(_safe_windows_component(part) for part in pieces[2:4]):
                return None
            names = pieces[4:]
        elif _WINDOWS_DRIVE.fullmatch(windows.drive):
            names = pieces[1:]
        else:
            return None
        if all(part in {"", "."} or _safe_windows_component(part) for part in names):
            return windows
        return None
    posix = PurePosixPath(value)
    return posix if posix.is_absolute() and ".." not in posix.parts else None


@lru_cache(maxsize=128)
def _mapping_root(value: str) -> PurePath | None:
    return absolute_media_server_path(value)


def relative_media_server_parts(path: PurePath, root: PurePath) -> tuple[str, ...] | None:
    """Read the suffix under a parsed root without creating any parent path objects."""

    if type(path) is not type(root):
        return None
    parts, root_parts = path.parts, root.parts
    prefix = parts[: len(root_parts)]
    if isinstance(path, PureWindowsPath):
        if tuple(part.lower() for part in prefix) != tuple(part.lower() for part in root_parts):
            return None
    elif prefix != root_parts:
        return None
    return parts[len(root_parts) :]


class _MediaSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)


class _LocalPathMapping(_MediaSettings):
    local_root: str

    @field_validator("local_root")
    @classmethod
    def _local_root_is_absolute(cls, value: str) -> str:
        path = absolute_media_server_path(value)
        if path is None:
            raise ValueError("The local library root must be a safe absolute path.")
        return str(path)


class MediaServerPathMapping(_LocalPathMapping):
    server_root: str

    @field_validator("server_root")
    @classmethod
    def _server_root_is_absolute(cls, value: str) -> str:
        path = absolute_media_server_path(value)
        if path is None:
            raise ValueError("The media server root must be a safe absolute path.")
        return str(path)


_NETWORK_SCHEMES = ("smb", "nfs")
_NETWORK_HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,251}[A-Za-z0-9])?|\[[0-9A-Fa-f:.]+\]")


def network_server_root(value: str) -> str | None:
    """Parse an ``smb://host/share/...`` or ``nfs://host/...`` server side (0.8.63).

    Kodi and box or phone players name files by network address. The address names a host and
    folders only: no user name or password, port, query, fragment, escapes, dot segments or
    control characters. The result has no trailing slash; ``None`` when it is not such an
    address."""

    if not value.isprintable() or any(character in value for character in "\\?#%@"):
        return None
    scheme, separator, rest = value.partition("://")
    if not separator or scheme.casefold() not in _NETWORK_SCHEMES:
        return None
    host, _slash, path = rest.partition("/")
    # A host name, an IPv4 address or a bracketed IPv6 address; a colon outside brackets would
    # name a port, which these addresses never carry.
    if _NETWORK_HOST.fullmatch(host) is None:
        return None
    parts = path.split("/") if path else []
    if parts and parts[-1] == "":
        parts.pop()
    if any(part in {"", ".", ".."} or part != part.strip() for part in parts):
        return None
    return "/".join((f"{scheme.casefold()}://{host}", *parts))


class NetworkPathMapping(_LocalPathMapping):
    """A mapping whose server side is a path or, for players that name files by network
    address, an ``smb://`` or ``nfs://`` address (0.8.63)."""

    server_root: str

    @field_validator("server_root")
    @classmethod
    def _server_root_is_valid(cls, value: str) -> str:
        network = network_server_root(value)
        if network is not None:
            return network
        path = absolute_media_server_path(value)
        if path is None:
            raise ValueError(
                "The server folder must be a safe absolute path or an smb:// or nfs:// address."
            )
        return str(path)

    @property
    def network(self) -> bool:
        return network_server_root(self.server_root) is not None


class NavidromePathMapping(_LocalPathMapping):
    library_id: int = Field(gt=0)
    server_folder: str = ""

    @model_validator(mode="after")
    def _validate_target(self) -> Self:
        NavidromeScanTarget(self.library_id, self.server_folder)
        return self


def _freeze_array(value: object) -> object:
    # Settings documents use JSON arrays. Freeze the in-memory sequence as well as its entries.
    return tuple(value) if isinstance(value, list) else value


def _validate_unique_roots(mappings: Sequence[_LocalPathMapping]) -> None:
    roots = {absolute_media_server_path(mapping.local_root) for mapping in mappings}
    if len(roots) != len(mappings):
        raise ValueError("Each local library root may appear only once per media server.")


class _ServerConnection(_MediaSettings):
    enabled: bool = False
    url: str = ""

    @field_validator("url")
    @classmethod
    def _validate_url(cls, value: str) -> str:
        if not value.strip():
            return ""
        return parse_server_endpoint(value, service="Media server", allow_base_path=True).base_url


class MediaServerConnection(_ServerConnection):
    playlist_user_id: str = Field(
        default="", pattern=r"^[A-Za-z0-9_-]{0,64}$", exclude_if=lambda value: not value
    )
    mappings: Annotated[tuple[MediaServerPathMapping, ...], BeforeValidator(_freeze_array)] = ()

    @model_validator(mode="after")
    def _validate_mappings(self) -> Self:
        _validate_unique_roots(self.mappings)
        return self


class NavidromeConnection(_ServerConnection):
    username: str = ""
    mappings: Annotated[tuple[NavidromePathMapping, ...], BeforeValidator(_freeze_array)] = ()
    save_cover_file: bool = False

    @model_serializer(mode="wrap")
    def _serialize(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        document: dict[str, Any] = handler(self)
        if not self.save_cover_file:
            document.pop("save_cover_file", None)
        return document

    @field_validator("username")
    @classmethod
    def _validate_username(cls, value: str) -> str:
        if value and not value.isprintable():
            raise ValueError("The Navidrome username must not contain control characters.")
        return value

    @model_validator(mode="after")
    def _validate_mappings(self) -> Self:
        _validate_unique_roots(self.mappings)
        return self


def validate_navidrome_connection(value: object) -> NavidromeConnection:
    """Validate an automation settings document before it can be serialized or saved."""
    try:
        return NavidromeConnection.model_validate(value)
    except ValidationError:
        raise ValueError(
            "Enter a valid Navidrome address, username and folder mappings. "
            "Store the Navidrome API key in desktop Settings."
        ) from None


def navidrome_reads_first(connection: NavidromeConnection, path: Path) -> bool:
    """Whether Navidrome knows this file, so it has to read new tags before the file moves."""

    return connection.enabled and map_navidrome_path(str(path), connection.mappings) is not None


def navidrome_apply_warning(
    connection: NavidromeConnection, manifests: Iterable[MutationManifest]
) -> str | None:
    # A mounted folder can preserve two spellings even when local Path equality
    # ignores case. Navidrome sees the spelling on its own server.
    if connection.enabled and any(
        manifest.requires_source_removal or str(manifest.source.path) != str(manifest.target_path)
        for manifest in manifests
    ):
        return (
            "Navidrome can lose plays, ratings and playlist places when a song's title, "
            "album or album artist changes together with its folder or file name. Only an "
            "unchanged MusicBrainz ID for the release-track protects it. A recording ID "
            "or a new ID does not."
        )
    return None


class JRiverConnection(_ServerConnection):
    """JRiver's address and folder mappings. Media Network credentials stay in the keyring."""

    mappings: Annotated[tuple[NetworkPathMapping, ...], BeforeValidator(_freeze_array)] = ()

    @model_validator(mode="before")
    @classmethod
    def _discard_legacy_user(cls, value: object, info: ValidationInfo) -> object:
        if info.context == "saved_settings" and isinstance(value, dict) and "username" in value:
            return {key: item for key, item in value.items() if key != "username"}
        return value

    @model_validator(mode="after")
    def _validate_mappings(self) -> Self:
        _validate_unique_roots(self.mappings)
        if any(mapping.network for mapping in self.mappings):
            raise ValueError(
                "JRiver names files by drive or network path, such as M:\\Music or "
                "\\\\NAS\\Music, never by an smb:// or nfs:// address."
            )
        return self


KODI_MAX_DEVICES = 8
_KODI_PLAYLIST_FOLDER_LENGTH = 1024


def kodi_playlist_folder(value: str) -> str:
    """A Kodi playlist folder as Settings keeps it (0.8.64): blank, or a safe absolute folder on
    this computer (a drive or network path on Windows), read lexically, never from the disk."""

    value = value.strip()
    if not value:
        return ""
    path = absolute_media_server_path(value) if len(value) <= _KODI_PLAYLIST_FOLDER_LENGTH else None
    local = path is not None and (
        isinstance(path, PureWindowsPath) if os.name == "nt" else isinstance(path, PurePosixPath)
    )
    if path is None or not local or ".." in path.parts:
        raise ValueError(
            "Kodi: Playlist folder needs a full folder path on this computer, such as "
            "C:\\Users\\you\\AppData\\Roaming\\Kodi\\userdata\\playlists\\music or "
            "\\\\libreelec\\Userdata\\playlists\\music, or blank."
        )
    return str(path)


class KodiConnection(_ServerConnection):
    """One Kodi device's web server (0.8.63): a name for it, its address, the web-server user
    (the password is in the credential store) and the folders as Kodi names them, by path or by
    an ``smb://`` or ``nfs://`` address. Several devices may be listed; devices that share one
    MySQL or MariaDB library are recognised and written through the first one only.

    0.8.64 (phase 2): ``playlist_folder`` is Kodi's music playlist folder as this computer
    reaches it (``application/kodi_playlists``), such as a Windows Kodi's
    ``%APPDATA%\\Kodi\\userdata\\playlists\\music`` or a LibreELEC box's shared Userdata folder.
    Blank (the default): Kodi's playlist files are only reported."""

    name: str = ""
    username: str = ""
    mappings: Annotated[tuple[NetworkPathMapping, ...], BeforeValidator(_freeze_array)] = ()
    playlist_folder: str = ""

    @field_validator("playlist_folder")
    @classmethod
    def _validate_playlist_folder(cls, value: str) -> str:
        return kodi_playlist_folder(value)

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        value = value.strip()
        if value and (not value.isprintable() or len(value) > 64):
            raise ValueError("A Kodi device name must be short printable text.")
        return value

    @field_validator("username")
    @classmethod
    def _validate_username(cls, value: str) -> str:
        if value and (not value.isprintable() or len(value) > 256):
            raise ValueError("The Kodi web-server user must be printable text.")
        return value

    @model_validator(mode="after")
    def _validate_mappings(self) -> Self:
        _validate_unique_roots(self.mappings)
        return self

    @property
    def label(self) -> str:
        """The device as every message names it: its own name ("Test Kodi"), or "Kodi" when it
        has none (0.8.64; 0.8.63 read "Kodi (Test Kodi)")."""

        return self.name or "Kodi"

    @property
    def possessive(self) -> str:
        """0.8.64: "Test Kodi's" for a named device ("Kodi's" without a name)."""

        return kodi_possessive(self.label)


def kodi_device_name(label: str) -> str:
    """0.8.64: a Kodi device's name from a label, a journaled one included: "Test Kodi" for
    "Test Kodi" and for 0.8.63's "Kodi (Test Kodi)", "Kodi" for "Kodi"."""

    if label.startswith("Kodi (") and label.endswith(")") and len(label) > 7:
        return label[6:-1]
    return label


def kodi_possessive(label: str) -> str:
    """0.8.64: the possessive of a Kodi device's label: "Test Kodi's" for "Test Kodi" and for
    "Kodi (Test Kodi)", "Kodi's" for "Kodi"."""

    return f"{kodi_device_name(label)}'s"


def validate_kodi_devices(devices: Sequence[KodiConnection]) -> tuple[KodiConnection, ...]:
    """At most eight devices; each address once; every device named when there are several."""

    if len(devices) > KODI_MAX_DEVICES:
        raise ValueError("BeatNeat keeps at most eight Kodi devices.")
    addresses = [device.url for device in devices if device.url]
    if len(set(addresses)) != len(addresses):
        raise ValueError("Each Kodi address may appear only once.")
    if len(devices) > 1:
        names = [device.name.casefold() for device in devices]
        if not all(names) or len(set(names)) != len(names):
            raise ValueError("Give each Kodi device its own name.")
    return tuple(devices)


def _longest_mapping[Mapping: _LocalPathMapping](
    path: str, mappings: Sequence[Mapping]
) -> tuple[Mapping, tuple[str, ...]] | None:
    source = absolute_media_server_path(path)
    if source is None:
        return None
    best_depth = 0
    best: tuple[Mapping, tuple[str, ...]] | None = None
    for mapping in mappings:
        root = _mapping_root(mapping.local_root)
        suffix = None if root is None else relative_media_server_parts(source, root)
        if suffix is None:
            continue
        depth = len(source.parts) - len(suffix)
        if depth > best_depth:
            best_depth = depth
            best = (mapping, suffix)
        elif depth == best_depth:
            best = None
    return best


def map_server_path(path: str, mappings: Sequence[MediaServerPathMapping]) -> str | None:
    """Translate a path below the most specific configured root."""

    match = _longest_mapping(path, mappings)
    if match is None:
        return None
    mapping, suffix = match
    root = _mapping_root(mapping.server_root)
    if root is None:
        return None
    target = absolute_media_server_path(str(root.joinpath(*suffix)))
    if target is None or relative_media_server_parts(target, root) != suffix:
        return None
    return str(target)


def map_network_path(path: str, mappings: Sequence[NetworkPathMapping]) -> str | None:
    """Translate a local path to the server's path or ``smb://``/``nfs://`` address (0.8.63)."""

    match = _longest_mapping(path, mappings)
    if match is None:
        return None
    mapping, suffix = match
    network = network_server_root(mapping.server_root)
    if network is None:
        root = _mapping_root(mapping.server_root)
        if root is None:
            return None
        target = absolute_media_server_path(str(root.joinpath(*suffix)))
        if target is None or relative_media_server_parts(target, root) != suffix:
            return None
        return str(target)
    if any(not part or "/" in part or "\\" in part for part in suffix):
        return None
    return "/".join((network, *suffix))


def local_path_for_server(server_path: str, mappings: Sequence[NetworkPathMapping]) -> str | None:
    """The local path of a file the server names, through the most specific mapping (0.8.63).

    The reverse of :func:`map_network_path`: a JRiver Check and the history copy read the
    server's own file names and need BeatNeat's path for each. ``None``: no mapping covers it.
    """

    best: tuple[int, str] | None = None
    tie = False
    for mapping in mappings:
        network = network_server_root(mapping.server_root)
        suffix: tuple[str, ...] | None
        if network is None:
            root = _mapping_root(mapping.server_root)
            source = absolute_media_server_path(server_path)
            suffix = (
                None
                if root is None or source is None
                else relative_media_server_parts(source, root)
            )
            depth = 0 if root is None else len(root.parts)
        else:
            # Compared piece by piece: folding "ß" makes a name longer.
            prefix, rest = server_path[: len(network) + 1], server_path[len(network) + 1 :]
            under = prefix.casefold() == (network + "/").casefold()
            suffix = tuple(rest.split("/")) if under else None
            depth = network.count("/")
        if suffix is None or any(part in {"", ".", ".."} for part in suffix):
            continue
        local = _mapping_root(mapping.local_root)
        if local is None:
            continue
        target = absolute_media_server_path(str(local.joinpath(*suffix)))
        if target is None or relative_media_server_parts(target, local) != suffix:
            continue
        if best is None or depth > best[0]:
            best, tie = (depth, str(target)), False
        elif depth == best[0]:
            tie = True
    return None if best is None or tie else best[1]


def map_navidrome_path(
    path: str, mappings: Sequence[NavidromePathMapping]
) -> tuple[int, str] | None:
    """Map a changed file to its exact parent folder under the assigned library."""

    match = _longest_mapping(path, mappings)
    if match is None:
        return None
    mapping, suffix = match
    if not suffix:
        return None
    folder = "/".join(part for part in (mapping.server_folder, *suffix[:-1]) if part)
    try:
        return mapping.library_id, NavidromeScanTarget(mapping.library_id, folder).folder
    except ValueError:
        # An unrepresentable folder must never become a request for its parent or the library.
        return None


def server_paths_overlap(left: str, right: str) -> bool:
    """Return whether one safe absolute server path contains the other."""

    left_path, right_path = absolute_media_server_path(left), _mapping_root(right)
    return (
        left_path is not None
        and right_path is not None
        and (
            relative_media_server_parts(left_path, right_path) is not None
            or relative_media_server_parts(right_path, left_path) is not None
        )
    )


_SHA256_HEX = re.compile(r"[0-9a-f]{64}")
TRUSTED_CERTIFICATE_SERVERS = ("jriver", "kodi", "navidrome")


class TrustedCertificate(_MediaSettings):
    """One self-signed certificate the owner approved for one connection (0.8.63, answer C5).

    The exact certificate is pinned by its SHA-256 fingerprint, never a certificate authority.
    ``other_name`` records that the owner approved a certificate issued for another name than
    the connection's host (the approval dialog showed ``names``); without it the host name is
    still checked. Machine-local: it stays on this computer and out of settings profiles."""

    server: Literal["jriver", "kodi", "navidrome"]
    url: str
    sha256: str
    subject: str = ""
    names: Annotated[tuple[str, ...], BeforeValidator(_freeze_array)] = ()
    not_before: str
    not_after: str
    other_name: bool = False
    approved_at: str

    @field_validator("url")
    @classmethod
    def _validate_url(cls, value: str) -> str:
        endpoint = parse_server_endpoint(value, service="Media server", allow_base_path=True)
        if endpoint.scheme != "https":
            raise ValueError("A trusted certificate belongs to an HTTPS address.")
        return endpoint.base_url

    @field_validator("sha256")
    @classmethod
    def _validate_fingerprint(cls, value: str) -> str:
        clean = value.replace(":", "").casefold()
        if _SHA256_HEX.fullmatch(clean) is None:
            raise ValueError("A certificate fingerprint is 64 hexadecimal digits.")
        return clean

    @field_validator("subject")
    @classmethod
    def _validate_subject(cls, value: str) -> str:
        if len(value) > 512 or not value.isprintable():
            raise ValueError("The certificate subject must be short printable text.")
        return value

    @field_validator("names")
    @classmethod
    def _validate_names(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(value) > 32 or any(len(name) > 253 or not name.isprintable() for name in value):
            raise ValueError("The certificate names must be short printable text.")
        return value

    @field_validator("not_before", "not_after", "approved_at")
    @classmethod
    def _validate_time(cls, value: str) -> str:
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is None:
            raise ValueError("A certificate time needs a time zone.")
        return moment.astimezone(UTC).isoformat()


def validate_trusted_certificates(
    certificates: Sequence[TrustedCertificate],
) -> tuple[TrustedCertificate, ...]:
    """One certificate per program and address."""

    keys = {(item.server, item.url) for item in certificates}
    if len(keys) != len(certificates):
        raise ValueError("Each connection can trust one certificate.")
    return tuple(certificates)


def trusted_certificate_for(
    certificates: Sequence[TrustedCertificate], server: str, url: str
) -> TrustedCertificate | None:
    """The approved certificate of one connection (``None``: none, or not an HTTPS address)."""

    try:
        endpoint = parse_server_endpoint(url, service="Media server", allow_base_path=True)
    except ValueError:
        return None
    if endpoint.scheme != "https":
        return None
    return next(
        (item for item in certificates if item.server == server and item.url == endpoint.base_url),
        None,
    )
