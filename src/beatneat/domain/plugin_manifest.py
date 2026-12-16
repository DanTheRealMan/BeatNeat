"""A plugin's manifest, its permissions and the grants a user gives them (plugins that propose).

A plugin package carries ``plugin.toml``: who it is, which API it speaks, what it contributes and
which permissions it requests. :func:`parse_manifest` reads it strictly: an unknown key, a wrong
type or a value out of range refuses the whole package (fail closed), so a permission this
version does not understand can never be granted.

Permissions are requested in the manifest and granted per plugin, one check box per permission
and per host. :class:`PluginGrants` holds what a user ticked; it may only be a part of what was
requested (:meth:`PluginGrants.check_within`). Reading audio together with any network host
needs its own, separate grant (``audio_with_network``), shown with a warning that names the hosts.

Everything here is pure: no file, database or network access.
"""

from __future__ import annotations

import math
import re
import tomllib
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from beatneat.domain.plugin_provider import valid_plugin_id
from beatneat.domain.why import forbidden_display_tokens

# The plugin API this host speaks: its own semantic version, separate from the app's.
PLUGIN_API_VERSION: Final = (1, 0)
# The one place the licence of the plugin SDK and protocol is chosen (the app itself stays
# GPL-3.0-or-later); the SDK, its templates and the protocol documents name this.
PLUGIN_SDK_LICENSE: Final = "MIT"
MANIFEST_SCHEMA: Final = 1
# The only runtime this version runs: a WebAssembly component of the plugin world.
RUNTIME: Final = "wasm-component"
WORLD_PATTERN: Final = re.compile(r"^(?:beatneat:plugin@|mp3-cleaner:plugin@)(\d+)\.(\d+)\.(\d+)$")

ContributionKind = Literal["source", "check", "report"]
CONTRIBUTION_KINDS: Final[tuple[ContributionKind, ...]] = ("source", "check", "report")
BatchKind = Literal["tracks", "album"]
LibraryAccess = Literal["tags", "tags_and_paths"]
GrantedLibraryAccess = Literal["none", "tags", "tags_and_paths"]
OptionType = Literal["boolean", "integer", "choice", "text"]

# The tag fields a plugin may propose, in Review's order, with their plain names.
PROPOSABLE_FIELDS: Final[Mapping[str, str]] = {
    "title": "Title",
    "artist": "Artist",
    "album": "Album",
    "album_artist": "Album artist",
    "date": "Date",
    "genre": "Genre",
    "composer": "Composer",
    "producer": "Producer",
    "publisher": "Publisher",
    "track": "Track number",
    "disc": "Disc number",
}
# A contribution may also propose a cover (with the Propose covers permission).
COVER: Final = "cover"

MAX_NAME_LENGTH: Final = 64
MAX_SUMMARY_LENGTH: Final = 200
MAX_CONTRIBUTIONS: Final = 20
MAX_HOSTS: Final = 10
MAX_OPTIONS: Final = 20
MAX_TEXT_OPTION_LENGTH: Final = 200
MAX_MANIFEST_BYTES: Final = 64 * 1024
_KEY: Final = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
_VERSION: Final = re.compile(r"^(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})$")
_HOST_LABEL: Final = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_LICENSE: Final = re.compile(
    r"^[A-Za-z0-9.+-]{1,40}(?: (?:AND|OR|WITH) [A-Za-z0-9.+-]{1,40}){0,4}$"
)
_API_CLAUSE: Final = re.compile(r"^(>=|<=|==|>|<)\s*(\d{1,3})\.(\d{1,3})$")
# Option words that would make an option a secret; version 1 holds no plugin credentials.
_SECRET_WORDS: Final = ("key", "token", "password", "secret", "credential", "cookie")
# Characters a plugin's name or a text it shows may not contain: the badge and the summary
# separate their parts with them, and control characters could hide text.
_RESERVED_CHARACTERS: Final = frozenset({"\N{MIDDLE DOT}", "\N{EM DASH}", "\n", "\r", "\t"})


class PluginManifestError(ValueError):
    """A manifest, a permission or a grant that this version refuses, in plain words."""


@dataclass(frozen=True, slots=True)
class PluginPermissions:
    """The permissions a manifest requests (or a reviewed list reviewed)."""

    library_metadata: LibraryAccess = "tags"
    read_audio: bool = False
    network: tuple[str, ...] = ()
    propose_tags: tuple[str, ...] = ()
    propose_covers: bool = False
    write_reports: bool = False

    def within(self, reviewed: PluginPermissions) -> bool:
        """Whether every permission here is also in ``reviewed`` (never more)."""

        return (
            _access_rank(self.library_metadata) <= _access_rank(reviewed.library_metadata)
            and (not self.read_audio or reviewed.read_audio)
            and set(self.network) <= set(reviewed.network)
            and set(self.propose_tags) <= set(reviewed.propose_tags)
            and (not self.propose_covers or reviewed.propose_covers)
            and (not self.write_reports or reviewed.write_reports)
        )

    def document(self) -> dict[str, Any]:
        return {
            "library_metadata": self.library_metadata,
            "read_audio": self.read_audio,
            "network": list(self.network),
            "propose_tags": list(self.propose_tags),
            "propose_covers": self.propose_covers,
            "write_reports": self.write_reports,
        }


@dataclass(frozen=True, slots=True)
class PluginOption:
    """One typed option of a contribution (never a secret)."""

    key: str
    name: str
    type: OptionType
    default: bool | int | str
    minimum: int | None = None
    maximum: int | None = None
    choices: tuple[str, ...] = ()
    max_length: int | None = None


@dataclass(frozen=True, slots=True)
class PluginContribution:
    """One source, check or report a plugin contributes, declared so it lists without running."""

    kind: ContributionKind
    key: str
    name: str
    # The component's export key the host calls for it.
    entry: str
    proposes: tuple[str, ...] = ()
    batch: BatchKind = "tracks"
    options: tuple[PluginOption, ...] = ()


@dataclass(frozen=True, slots=True)
class PluginManifest:
    """A validated ``plugin.toml``."""

    id: str
    name: str
    version: str
    api: str
    runtime: str
    world: str
    summary: str
    author_name: str
    author_contact: str | None
    license: str
    permissions: PluginPermissions
    contributions: tuple[PluginContribution, ...]

    @property
    def version_key(self) -> tuple[int, int, int]:
        return version_key(self.version)

    def document(self) -> dict[str, Any]:
        """The manifest as the plugin operations report it."""

        return {
            "schema": MANIFEST_SCHEMA,
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "api": self.api,
            "runtime": self.runtime,
            "world": self.world,
            "summary": self.summary,
            "author": {"name": self.author_name, "contact": self.author_contact},
            "license": self.license,
            "permissions": self.permissions.document(),
            "contributions": [
                {
                    "kind": item.kind,
                    "key": item.key,
                    "name": item.name,
                    "entry": item.entry,
                    "proposes": list(item.proposes),
                    "batch": item.batch,
                    "options": [
                        {
                            key: value
                            for key, value in (
                                ("key", option.key),
                                ("name", option.name),
                                ("type", option.type),
                                ("default", option.default),
                                ("minimum", option.minimum),
                                ("maximum", option.maximum),
                                ("choices", list(option.choices) or None),
                                ("max_length", option.max_length),
                            )
                            if value is not None
                        }
                        for option in item.options
                    ],
                }
                for item in self.contributions
            ],
        }


# -- versions and the API range --------------------------------------------------------------


def version_key(version: str) -> tuple[int, int, int]:
    """A plugin version (``MAJOR.MINOR.PATCH``) as a comparable tuple."""

    match = _VERSION.fullmatch(version)
    if match is None:
        raise PluginManifestError(
            "A plugin version is three numbers joined by dots, such as 1.2.0."
        )
    major, minor, patch = (int(part) for part in match.groups())
    return major, minor, patch


def api_supported(spec: str, version: tuple[int, int] = PLUGIN_API_VERSION) -> bool:
    """Whether the host's plugin API ``version`` satisfies the manifest's ``api`` range.

    The range is comma-separated clauses such as ``>=1.0,<2.0``; every clause must hold."""

    clauses = [part.strip() for part in spec.split(",")]
    if not clauses or len(clauses) > 4 or any(not clause for clause in clauses):
        raise PluginManifestError("The API range is clauses such as >=1.0,<2.0.")
    for clause in clauses:
        match = _API_CLAUSE.fullmatch(clause)
        if match is None:
            raise PluginManifestError("The API range is clauses such as >=1.0,<2.0.")
        operator, major, minor = match.group(1), int(match.group(2)), int(match.group(3))
        bound = (major, minor)
        holds = {
            ">=": version >= bound,
            "<=": version <= bound,
            "==": version == bound,
            ">": version > bound,
            "<": version < bound,
        }[operator]
        if not holds:
            return False
    return True


# -- the manifest ----------------------------------------------------------------------------


def parse_manifest(text: str) -> PluginManifest:
    """Read ``plugin.toml`` strictly; raises :class:`PluginManifestError` in plain words."""

    if len(text.encode("utf-8")) > MAX_MANIFEST_BYTES:
        raise PluginManifestError("The manifest is larger than 64 KB.")
    try:
        document = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise PluginManifestError("The manifest is not valid TOML.") from exc
    return manifest_from_document(document)


def manifest_from_document(document: Mapping[str, Any]) -> PluginManifest:
    _only(
        document,
        {
            "schema",
            "id",
            "name",
            "version",
            "api",
            "runtime",
            "world",
            "summary",
            "author",
            "license",
            "permissions",
            "contributions",
        },
        "the manifest",
    )
    if document.get("schema") != MANIFEST_SCHEMA or isinstance(document.get("schema"), bool):
        raise PluginManifestError("This version reads manifests of schema 1 only.")
    plugin_id = document.get("id")
    if not valid_plugin_id(plugin_id):
        raise PluginManifestError(
            "The plugin id is lower case words joined by hyphens, at most 48 characters."
        )
    name = shown_text(document.get("name"), "The plugin's name", MAX_NAME_LENGTH)
    version = _string(document.get("version"), "The plugin version", 16)
    version_key(version)
    api = _string(document.get("api"), "The API range", 40)
    api_supported(api)
    runtime = document.get("runtime")
    if runtime != RUNTIME:
        raise PluginManifestError("This version runs WebAssembly components only.")
    world = _string(document.get("world"), "The plugin world", 40)
    world_match = WORLD_PATTERN.fullmatch(world)
    if world_match is None or int(world_match.group(1)) != PLUGIN_API_VERSION[0]:
        raise PluginManifestError("The plugin world is not one this version provides.")
    summary = shown_text(document.get("summary"), "The plugin's summary", MAX_SUMMARY_LENGTH)
    author = document.get("author")
    if not isinstance(author, Mapping):
        raise PluginManifestError("The manifest names its author in an author table.")
    _only(author, {"name", "contact"}, "the author table")
    author_name = shown_text(author.get("name"), "The author's name", 100)
    contact = author.get("contact")
    author_contact = None
    if contact is not None:
        author_contact = _string(contact, "The author's contact", 200)
        if not author_contact.startswith("https://") or any(
            character.isspace() for character in author_contact
        ):
            raise PluginManifestError("The author's contact is an https:// address.")
    license_text = _string(document.get("license"), "The licence", 120)
    if _LICENSE.fullmatch(license_text) is None:
        raise PluginManifestError("The licence is an SPDX expression such as MIT.")
    permissions = permissions_from_document(document.get("permissions"))
    contributions = _contributions(document.get("contributions"), permissions)
    return PluginManifest(
        id=str(plugin_id),
        name=name,
        version=version,
        api=api,
        runtime=RUNTIME,
        world=world,
        summary=summary,
        author_name=author_name,
        author_contact=author_contact,
        license=license_text,
        permissions=permissions,
        contributions=contributions,
    )


def permissions_from_document(value: object) -> PluginPermissions:
    """The ``[permissions]`` table (also a reviewed list's reviewed permissions)."""

    if value is None:
        return PluginPermissions()
    if not isinstance(value, Mapping):
        raise PluginManifestError("The permissions are a table.")
    _only(
        value,
        {
            "library_metadata",
            "read_audio",
            "network",
            "propose_tags",
            "propose_covers",
            "write_reports",
        },
        "the permissions",
    )
    access = value.get("library_metadata", "tags")
    if access not in ("tags", "tags_and_paths"):
        raise PluginManifestError("Read library metadata is tags or tags_and_paths.")
    fields = _string_list(value.get("propose_tags", []), "Propose tag changes", 11)
    unknown = [item for item in fields if item not in PROPOSABLE_FIELDS]
    if unknown:
        raise PluginManifestError("A plugin can propose only the tag fields Review shows.")
    hosts = tuple(
        normalized_host(item)
        for item in _string_list(value.get("network", []), "Network", MAX_HOSTS)
    )
    if len(set(hosts)) != len(hosts):
        raise PluginManifestError("Each network host is named once.")
    return PluginPermissions(
        library_metadata=access,
        read_audio=_boolean(value.get("read_audio", False), "Read audio"),
        network=hosts,
        propose_tags=tuple(field for field in PROPOSABLE_FIELDS if field in fields),
        propose_covers=_boolean(value.get("propose_covers", False), "Propose covers"),
        write_reports=_boolean(value.get("write_reports", False), "Write reports"),
    )


def normalized_host(value: str) -> str:
    """A declared network host: a DNS name of two or more labels, never an address or a port."""

    host = value.strip().casefold().rstrip(".")
    labels = host.split(".")
    if (
        not host
        or len(host) > 253
        or len(labels) < 2
        or any(_HOST_LABEL.fullmatch(label) is None for label in labels)
        or labels[-1].isdigit()
        or host == "localhost"
        or host.endswith(".localhost")
    ):
        raise PluginManifestError(
            "A network host is a public name such as api.example.org, never an address."
        )
    return host


def _contributions(value: object, permissions: PluginPermissions) -> tuple[PluginContribution, ...]:
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_CONTRIBUTIONS:
        raise PluginManifestError("A plugin declares between 1 and 20 contributions.")
    contributions: list[PluginContribution] = []
    keys: set[str] = set()
    allowed = set(permissions.propose_tags) | ({COVER} if permissions.propose_covers else set())
    for item in value:
        if not isinstance(item, Mapping):
            raise PluginManifestError("Each contribution is a table.")
        _only(
            item,
            {"kind", "key", "name", "entry", "proposes", "batch", "options"},
            "a contribution",
        )
        kind = item.get("kind")
        if kind not in CONTRIBUTION_KINDS:
            raise PluginManifestError("A contribution is a source, a check or a report.")
        key = _key(item.get("key"), "A contribution's key")
        if key in keys:
            raise PluginManifestError("Each contribution has its own key.")
        keys.add(key)
        name = shown_text(item.get("name"), "A contribution's name", 80)
        entry = _key(item.get("entry"), "A contribution's entry", 64)
        proposes = _string_list(item.get("proposes", []), "What a contribution proposes", 12)
        if len(set(proposes)) != len(proposes):
            raise PluginManifestError("A contribution names each field it proposes once.")
        if kind == "report" and proposes:
            raise PluginManifestError("A report proposes nothing; reports are read-only.")
        if not set(proposes) <= allowed:
            raise PluginManifestError(
                "A contribution proposes only fields its plugin requests permission for."
            )
        batch = item.get("batch", "tracks")
        if batch not in ("tracks", "album"):
            raise PluginManifestError("A contribution's batch is tracks or album.")
        contributions.append(
            PluginContribution(
                kind=kind,
                key=key,
                name=name,
                entry=entry,
                proposes=tuple(proposes),
                batch=batch,
                options=_options(item.get("options", [])),
            )
        )
    return tuple(contributions)


def _options(value: object) -> tuple[PluginOption, ...]:
    if not isinstance(value, list) or len(value) > MAX_OPTIONS:
        raise PluginManifestError("A contribution has at most 20 options.")
    options: list[PluginOption] = []
    keys: set[str] = set()
    for item in value:
        if not isinstance(item, Mapping):
            raise PluginManifestError("Each option is a table.")
        _only(
            item,
            {"key", "name", "type", "default", "minimum", "maximum", "choices", "max_length"},
            "an option",
        )
        key = _key(item.get("key"), "An option's key")
        name = shown_text(item.get("name"), "An option's name", 80)
        folded = f"{key} {name}".casefold()
        if any(word in folded for word in _SECRET_WORDS):
            raise PluginManifestError("Plugin options never hold keys, tokens or passwords.")
        if key in keys:
            raise PluginManifestError("Each option has its own key.")
        keys.add(key)
        kind = item.get("type")
        default = item.get("default")
        if kind == "boolean":
            options.append(PluginOption(key, name, "boolean", _boolean(default, name)))
        elif kind == "integer":
            minimum = _integer(item.get("minimum"), name)
            maximum = _integer(item.get("maximum"), name)
            number = _integer(default, name)
            if not minimum <= number <= maximum:
                raise PluginManifestError("An integer option's default is within its range.")
            options.append(PluginOption(key, name, "integer", number, minimum, maximum))
        elif kind == "choice":
            choices = _string_list(item.get("choices"), "An option's choices", 20)
            if not choices or not isinstance(default, str) or default not in choices:
                raise PluginManifestError("A choice option's default is one of its choices.")
            for choice in choices:
                shown_text(choice, "A choice", 80)
            options.append(PluginOption(key, name, "choice", default, choices=tuple(choices)))
        elif kind == "text":
            limit = _integer(item.get("max_length", MAX_TEXT_OPTION_LENGTH), name)
            if not 1 <= limit <= MAX_TEXT_OPTION_LENGTH or not isinstance(default, str):
                raise PluginManifestError("A text option holds at most 200 characters.")
            if len(default) > limit:
                raise PluginManifestError("A text option's default fits its length.")
            options.append(PluginOption(key, name, "text", default, max_length=limit))
        else:
            raise PluginManifestError("An option is boolean, integer, choice or text.")
    return tuple(options)


# -- texts a person reads --------------------------------------------------------------------


def shown_text(value: object, what: str, limit: int) -> str:
    """A text a person will read (a name, a summary, a reason): non-empty, at most ``limit``
    characters, normalized, without control characters, rule codes or internal identifiers."""

    if not isinstance(value, str):
        raise PluginManifestError(f"{what} is text.")
    text = " ".join(unicodedata.normalize("NFC", value).split())
    if not text or len(text) > limit:
        raise PluginManifestError(f"{what} is between 1 and {limit} characters.")
    if any(character in _RESERVED_CHARACTERS for character in value) or any(
        unicodedata.category(character) in {"Cc", "Cf", "Cs", "Co"} for character in value
    ):
        raise PluginManifestError(f"{what} holds characters a person cannot read.")
    if forbidden_display_tokens(text):
        raise PluginManifestError(f"{what} holds internal names or codes; use plain words.")
    return text


def _only(document: Mapping[str, Any], allowed: set[str], where: str) -> None:
    unknown = sorted(str(key) for key in document if key not in allowed)
    if unknown:
        raise PluginManifestError(f"Unknown entries in {where}: {', '.join(unknown)}.")


def _string(value: object, what: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise PluginManifestError(f"{what} is text of at most {limit} characters.")
    return value.strip()


def _key(value: object, what: str, limit: int = 48) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= limit or _KEY.fullmatch(value) is None:
        raise PluginManifestError(f"{what} is lower case words joined by hyphens.")
    return value


def _string_list(value: object, what: str, limit: int) -> list[str]:
    if not isinstance(value, list) or len(value) > limit:
        raise PluginManifestError(f"{what} is a list of at most {limit} names.")
    if any(not isinstance(item, str) or not item.strip() for item in value):
        raise PluginManifestError(f"{what} is a list of names.")
    return [item.strip() for item in value]


def _boolean(value: object, what: str) -> bool:
    if not isinstance(value, bool):
        raise PluginManifestError(f"{what} is true or false.")
    return value


def _integer(value: object, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not -(10**9) <= value <= 10**9:
        raise PluginManifestError(f"{what} is a whole number.")
    return value


def _access_rank(access: str) -> int:
    return {"none": 0, "tags": 1, "tags_and_paths": 2}[access]


# -- grants ----------------------------------------------------------------------------------

# Grant keys as every interface names them: ``library_metadata:tags``, ``read_audio``,
# ``network:api.example.org``, ``propose_tags:title``, ``propose_covers``, ``write_reports`` and
# ``audio_with_network``.
AUDIO_WITH_NETWORK: Final = "audio_with_network"


@dataclass(frozen=True, slots=True)
class PluginGrants:
    """What a user granted a plugin: never more than its manifest requests."""

    library_metadata: GrantedLibraryAccess = "none"
    read_audio: bool = False
    network: tuple[str, ...] = ()
    propose_tags: tuple[str, ...] = ()
    propose_covers: bool = False
    write_reports: bool = False
    # The separate grant that lets a plugin hold Read audio and network hosts together.
    audio_with_network: bool = False

    def grant_keys(self) -> tuple[str, ...]:
        """The grants as sorted grant keys."""

        keys: list[str] = []
        if self.library_metadata != "none":
            keys.append(f"library_metadata:{self.library_metadata}")
        if self.read_audio:
            keys.append("read_audio")
        keys += [f"network:{host}" for host in self.network]
        keys += [f"propose_tags:{name}" for name in self.propose_tags]
        if self.propose_covers:
            keys.append("propose_covers")
        if self.write_reports:
            keys.append("write_reports")
        if self.audio_with_network:
            keys.append(AUDIO_WITH_NETWORK)
        return tuple(sorted(keys))

    def check_within(self, requested: PluginPermissions) -> None:
        """Refuse a grant the manifest never requested, and Read audio with a network host
        without the separate grant."""

        if _access_rank(self.library_metadata) > _access_rank(requested.library_metadata):
            raise PluginManifestError("Only the library access the plugin requests can be granted.")
        if self.read_audio and not requested.read_audio:
            raise PluginManifestError("This plugin does not request Read audio.")
        if not set(self.network) <= set(requested.network):
            raise PluginManifestError("Only the network hosts the plugin declares can be granted.")
        if not set(self.propose_tags) <= set(requested.propose_tags):
            raise PluginManifestError("Only the fields the plugin requests can be granted.")
        if self.propose_covers and not requested.propose_covers:
            raise PluginManifestError("This plugin does not request Propose covers.")
        if self.write_reports and not requested.write_reports:
            raise PluginManifestError("This plugin does not request Write reports.")
        if self.audio_with_network and not (self.read_audio and self.network):
            raise PluginManifestError(
                "Send what it hears is granted only with Read audio and a network host."
            )
        if self.read_audio and self.network and not self.audio_with_network:
            raise PluginManifestError(
                "Read audio together with a network host needs its own grant, Send what it hears."
            )

    def effective(self) -> PluginGrants:
        """The grants a run gets: Read audio is withheld when network hosts are granted
        without the separate grant (a stored set that broke the rule fails closed)."""

        if self.read_audio and self.network and not self.audio_with_network:
            return PluginGrants(
                library_metadata=self.library_metadata,
                read_audio=False,
                network=self.network,
                propose_tags=self.propose_tags,
                propose_covers=self.propose_covers,
                write_reports=self.write_reports,
            )
        return self

    def narrower_than_or_equal(self, other: PluginGrants) -> bool:
        """Whether every grant here is also in ``other`` (a revoke, never a widening)."""

        return set(self.grant_keys()) <= set(other.grant_keys())

    def document(self) -> dict[str, Any]:
        return {
            "library_metadata": self.library_metadata,
            "read_audio": self.read_audio,
            "network": list(self.network),
            "propose_tags": list(self.propose_tags),
            "propose_covers": self.propose_covers,
            "write_reports": self.write_reports,
            "audio_with_network": self.audio_with_network,
        }


def grants_from_keys(keys: Iterable[object]) -> PluginGrants:
    """Grants from grant keys (any interface's ``grants`` argument)."""

    access: GrantedLibraryAccess = "none"
    read_audio = propose_covers = write_reports = audio_with_network = False
    hosts: list[str] = []
    fields: list[str] = []
    seen: set[str] = set()
    for raw in keys:
        if not isinstance(raw, str) or not raw.strip() or len(raw) > 300:
            raise PluginManifestError("Each grant is a grant name, such as propose_tags:title.")
        key = raw.strip()
        if key in seen:
            continue
        seen.add(key)
        name, _, value = key.partition(":")
        if name == "library_metadata" and value in ("tags", "tags_and_paths"):
            if access != "none":
                raise PluginManifestError("Grant one kind of library access.")
            access = "tags" if value == "tags" else "tags_and_paths"
        elif name == "read_audio" and not value:
            read_audio = True
        elif name == "network" and value:
            hosts.append(normalized_host(value))
        elif name == "propose_tags" and value in PROPOSABLE_FIELDS:
            fields.append(value)
        elif name == "propose_covers" and not value:
            propose_covers = True
        elif name == "write_reports" and not value:
            write_reports = True
        elif name == AUDIO_WITH_NETWORK and not value:
            audio_with_network = True
        else:
            raise PluginManifestError(f"Unknown grant: {key}.")
    return PluginGrants(
        library_metadata=access,
        read_audio=read_audio,
        network=tuple(sorted(set(hosts))),
        propose_tags=tuple(field for field in PROPOSABLE_FIELDS if field in fields),
        propose_covers=propose_covers,
        write_reports=write_reports,
        audio_with_network=audio_with_network,
    )


def grants_from_document(value: object) -> PluginGrants:
    """Stored grants (``PluginGrants.document``)."""

    if not isinstance(value, Mapping):
        raise PluginManifestError("Stored grants are unreadable.")
    keys: list[str] = []
    access = value.get("library_metadata", "none")
    if access not in ("none", "tags", "tags_and_paths"):
        raise PluginManifestError("Stored grants are unreadable.")
    if access != "none":
        keys.append(f"library_metadata:{access}")
    for flag in ("read_audio", "propose_covers", "write_reports", AUDIO_WITH_NETWORK):
        if value.get(flag) is True:
            keys.append(flag)
    keys += [f"network:{host}" for host in value.get("network", []) or []]
    keys += [f"propose_tags:{name}" for name in value.get("propose_tags", []) or []]
    return grants_from_keys(keys)


def default_grants(requested: PluginPermissions) -> PluginGrants:
    """What a preview ticks when the caller names no grants: every requested permission except
    Read audio and the network hosts, which always start unticked."""

    return PluginGrants(
        library_metadata=requested.library_metadata,
        propose_tags=requested.propose_tags,
        propose_covers=requested.propose_covers,
        write_reports=requested.write_reports,
    )


def update_grants(previous: PluginGrants, requested: PluginPermissions) -> PluginGrants:
    """An update's starting grants: what was granted and the new version still requests (wider
    library access granted before becomes the narrower access requested now). New permissions
    start unticked."""

    allowed = set(_requested_keys(requested))
    kept = [key for key in previous.grant_keys() if key in allowed]
    if (
        previous.library_metadata == "tags_and_paths"
        and "library_metadata:tags_and_paths" not in allowed
        and "library_metadata:tags" in allowed
    ):
        kept.append("library_metadata:tags")
    grants = grants_from_keys(kept)
    if grants.audio_with_network and not (grants.read_audio and grants.network):
        kept = [key for key in kept if key != AUDIO_WITH_NETWORK]
        grants = grants_from_keys(kept)
    if grants.read_audio and grants.network and not grants.audio_with_network:
        grants = grants_from_keys(key for key in kept if key != "read_audio")
    return grants


def _requested_keys(requested: PluginPermissions) -> tuple[str, ...]:
    keys = [f"library_metadata:{requested.library_metadata}"]
    if requested.library_metadata == "tags_and_paths":
        keys.append("library_metadata:tags")
    if requested.read_audio:
        keys.append("read_audio")
    keys += [f"network:{host}" for host in requested.network]
    keys += [f"propose_tags:{name}" for name in requested.propose_tags]
    if requested.propose_covers:
        keys.append("propose_covers")
    if requested.write_reports:
        keys.append("write_reports")
    if requested.read_audio and requested.network:
        keys.append(AUDIO_WITH_NETWORK)
    return tuple(keys)


# -- permissions in plain words -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PermissionLine:
    """One check box of an install or grant preview."""

    grant: str
    label: str
    detail: str
    granted: bool
    warning: str | None = None

    def document(self) -> dict[str, Any]:
        document: dict[str, Any] = {
            "grant": self.grant,
            "label": self.label,
            "detail": self.detail,
            "granted": self.granted,
        }
        if self.warning:
            document["warning"] = self.warning
        return document


def permission_lines(
    requested: PluginPermissions, granted: PluginGrants
) -> tuple[PermissionLine, ...]:
    """Every permission the plugin requests, in plain words, and whether it is granted."""

    lines: list[PermissionLine] = []
    if requested.library_metadata == "tags_and_paths":
        lines.append(
            PermissionLine(
                "library_metadata:tags_and_paths",
                "Read library metadata: tags and file paths",
                "Tracks' tags, length, format, bit rate, whether they have a cover, MusicBrainz "
                "IDs and their file paths. Never settings, credentials or the database.",
                granted.library_metadata == "tags_and_paths",
            )
        )
    lines.append(
        PermissionLine(
            "library_metadata:tags",
            "Read library metadata: tags only",
            "Tracks' tags, length, format, bit rate, whether they have a cover and MusicBrainz "
            "IDs, without file paths. Never settings, credentials or the database.",
            granted.library_metadata == "tags",
        )
    )
    if requested.read_audio:
        lines.append(
            PermissionLine(
                "read_audio",
                "Read audio",
                "Short excerpts the app decodes (at most 30 seconds, mono) or the fingerprint; "
                "never the file itself.",
                granted.read_audio,
            )
        )
    lines += [
        PermissionLine(
            f"network:{host}",
            f"Network: {host}",
            f"The app makes HTTPS requests for the plugin to {host} only. That host receives "
            "what the plugin sends it.",
            host in granted.network,
        )
        for host in requested.network
    ]
    lines += [
        PermissionLine(
            f"propose_tags:{name}",
            f"Propose changes to {PROPOSABLE_FIELDS[name]}",
            "Its proposals wait in Review with a plugin badge; nothing is written until you "
            "approve and apply them.",
            name in granted.propose_tags,
        )
        for name in requested.propose_tags
    ]
    if requested.propose_covers:
        lines.append(
            PermissionLine(
                "propose_covers",
                "Propose covers",
                "Covers from its declared hosts wait in Review; nothing is embedded until you "
                "approve and apply them.",
                granted.propose_covers,
            )
        )
    if requested.write_reports:
        lines.append(
            PermissionLine(
                "write_reports",
                "Write reports",
                "The app saves the plugin's reports in the reports folder; the plugin writes no "
                "file itself.",
                granted.write_reports,
            )
        )
    if requested.read_audio and requested.network:
        lines.append(
            PermissionLine(
                AUDIO_WITH_NETWORK,
                "Send what it hears",
                "Lets the plugin read audio excerpts and reach its network hosts in the same run.",
                granted.audio_with_network,
                warning=audio_network_warning(requested.network),
            )
        )
    return tuple(lines)


def audio_network_warning(hosts: Sequence[str]) -> str:
    """The strong warning of the audio-with-network grant, naming the declared hosts."""

    named = ", ".join(hosts)
    return (
        f"Warning: with this grant, anything the plugin learns from your audio can be sent to "
        f"{named}. The app sends only to these hosts, but it cannot see what the plugin puts in "
        "a request. Grant it only if you trust this plugin and these hosts; you can revoke it at "
        "any time."
    )


def bounded_number(value: object, minimum: int, maximum: int) -> int:
    """A whole number in ``[minimum, maximum]`` (a plugin's own limit), else refused."""

    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or (isinstance(value, float) and not math.isfinite(value))
        or int(value) != value
        or not minimum <= int(value) <= maximum
    ):
        raise PluginManifestError(f"A limit is a whole number from {minimum} to {maximum}.")
    return int(value)


@dataclass(frozen=True, slots=True)
class PluginLimits:
    """A plugin's proposal limits: the lowest of the global settings, the reviewed list's and the
    plugin's own (each may only lower them)."""

    proposals_per_run: int
    proposals_per_day: int
    batch_seconds: int
    memory_mb: int
    sources: Mapping[str, str] = field(default_factory=dict)


def effective_limits(
    *,
    per_run: int,
    per_day: int,
    batch_seconds: int,
    memory_mb: int,
    lower: Iterable[Mapping[str, object]] = (),
) -> PluginLimits:
    """The global limits lowered by each mapping of ``lower`` (never raised)."""

    values = {
        "proposals_per_run": per_run,
        "proposals_per_day": per_day,
        "batch_seconds": batch_seconds,
        "memory_mb": memory_mb,
    }
    for overrides in lower:
        for key, value in overrides.items():
            if key in values and isinstance(value, int) and not isinstance(value, bool):
                values[key] = min(values[key], max(1, value))
    return PluginLimits(
        proposals_per_run=values["proposals_per_run"],
        proposals_per_day=values["proposals_per_day"],
        batch_seconds=values["batch_seconds"],
        memory_mb=values["memory_mb"],
    )


__all__ = [
    "AUDIO_WITH_NETWORK",
    "CONTRIBUTION_KINDS",
    "COVER",
    "MANIFEST_SCHEMA",
    "PLUGIN_API_VERSION",
    "PROPOSABLE_FIELDS",
    "RUNTIME",
    "PermissionLine",
    "PluginContribution",
    "PluginGrants",
    "PluginLimits",
    "PluginManifest",
    "PluginManifestError",
    "PluginOption",
    "PluginPermissions",
    "api_supported",
    "audio_network_warning",
    "bounded_number",
    "default_grants",
    "effective_limits",
    "grants_from_document",
    "grants_from_keys",
    "manifest_from_document",
    "normalized_host",
    "parse_manifest",
    "permission_lines",
    "permissions_from_document",
    "shown_text",
    "update_grants",
    "version_key",
]
