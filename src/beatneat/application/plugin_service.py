"""Install, update, grant, enable, disable and remove plugins (plugins that propose).

Every change that gives a plugin more power is a preview, then a confirmation bound to that
preview, as the app's file writes are: the preview names the plugin, its version and every
permission in plain words and returns a ``confirmation_id``. The confirmation is stored
(``plugin_confirmations``) with a digest of exactly what the preview showed (the package's
SHA-256, its manifest, the reviewed list that holds it, the grants, the destination) and the
plugin record's **revision**, which every change to the plugin raises; it expires after ten
minutes and is used once. The execute step builds the same preview again and, inside its own
write transaction, uses the confirmation only when the digest and the revision are still the
same, and saves the plugin only against that revision. So a confirmation never outlives a
change: after a revoke, granting again needs a new preview. Revoking a permission, disabling a
plugin and the journal reads need no preview (a revoke still raises the revision).

The desktop and the automation interfaces (API, MCP, command line) do the same things with the
same checks (automation may install, update and grant, with full parity).
On an ``automation`` call, ``plugin_automation_installs`` (on by default, changed only in desktop
Settings) can refuse installs, updates and new grants.

Every install, update, grant, revoke, enable, disable and removal is a journal entry
(``plugin_journal``, append-only). Removal moves the reviewed package's folder into the plugin
folder's ``removed`` folder (managed recovery; nothing is deleted), withdraws the plugin's
waiting proposals when ``plugin_removal_proposals`` says so, and keeps its history.

Nothing here runs plugin code: the runtime is ``application/plugin_process`` behind
``application/plugin_runtime``. Every method
reads files and the database, so none runs on the GUI thread.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from beatneat.application.plugin_packages import (
    PluginPackage,
    install_folder,
    memory_needs,
    read_development_folder,
    read_package,
    unpack,
    verify_installed,
)
from beatneat.application.plugin_proposals import plugin_limits
from beatneat.application.plugin_runtime import PluginRuntime, default_runtime
from beatneat.application.plugin_sandbox_cleanup import (
    SandboxRemovalRefused,
    runtime_folder,
)
from beatneat.application.plugin_sandbox_cleanup import preview as sandbox_preview
from beatneat.application.plugin_sandbox_cleanup import remove as sandbox_remove
from beatneat.application.plugin_trust import (
    PluginTrustError,
    TrustAuthority,
    TrustVerdict,
    evaluate_package,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.plugin_repository import (
    Approval,
    ConfirmationOperation,
    InstalledPlugin,
    PluginConfirmationRefused,
    PluginRecordChanged,
    PluginRepository,
    PluginState,
)
from beatneat.db.repositories import RootRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.plugin_manifest import (
    AUDIO_WITH_NETWORK,
    PluginGrants,
    PluginManifest,
    PluginManifestError,
    api_supported,
    audio_network_warning,
    default_grants,
    grants_from_document,
    grants_from_keys,
    manifest_from_document,
    permission_lines,
    update_grants,
)
from beatneat.domain.plugin_package import COMPONENT_NAME, PluginPackageError
from beatneat.domain.plugin_provider import origin_badge, valid_plugin_id
from beatneat.filesystem.path_identity import library_key

Origin = Literal["desktop", "automation"]
IN_DEVELOPMENT = "In development"
AUTOMATION_OFF = (
    "Automation may not install or update plugins or grant their permissions on this computer "
    "(Automation may install plugins is off in Settings > Plugins > Plugins). Use the desktop app."
)
_JOURNAL_LIMIT = 500


class PluginRefused(ValueError):
    """A plugin change this host refuses, in plain words."""


def _confirmation(kind: str, document: Mapping[str, Any]) -> str:
    text = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(f"plugin {kind}:{text}".encode()).hexdigest()


def _inside(child: str, parent: str) -> bool:
    if child == parent:
        return True
    return any(child.startswith(parent.rstrip(sep) + sep) for sep in ("\\", "/"))


@dataclass(frozen=True, slots=True)
class _PackagePlan:
    """An install or update, built the same way by its preview and its execute."""

    package: PluginPackage
    verdict: TrustVerdict | None
    grants: PluginGrants
    approval: Approval
    limits: Mapping[str, int]
    destination: Path | None
    reuse_destination: bool
    state_after: PluginState
    previous: InstalledPlugin | None
    # The digest of what the preview shows, and the plugin's revision it was built on.
    binding: str
    revision: int
    preview: dict[str, Any]


@dataclass(frozen=True, slots=True)
class _PermissionPlan:
    plugin: InstalledPlugin
    current: PluginGrants
    grants: PluginGrants
    added: tuple[str, ...]
    removed: tuple[str, ...]
    binding: str
    preview: dict[str, Any]


@dataclass(frozen=True, slots=True)
class _RemovalPlan:
    plugin: InstalledPlugin
    waiting: tuple[str, ...]
    withdraw: bool
    binding: str
    preview: dict[str, Any]


class PluginService:
    """The plugin operations every interface shares."""

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        settings: Callable[[], UserSettings],
        data_dir: Path,
        trust: TrustAuthority | None = None,
        runtime: PluginRuntime | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._data_dir = data_dir
        self._trust = trust or TrustAuthority()
        self.runtime: PluginRuntime = runtime or default_runtime(data_dir / "plugins" / "host")
        self._clock = clock or (lambda: datetime.now(UTC))

    # -- the plugin folder -------------------------------------------------------------------

    def plugin_folder(self, settings: UserSettings | None = None) -> Path:
        """Where plugins are unpacked: ``plugin_folder``, else the data folder's ``plugins``."""

        settings = settings or self._settings()
        return (
            Path(settings.plugin_folder) if settings.plugin_folder else self._data_dir / "plugins"
        )

    def _checked_folder(self, settings: UserSettings) -> Path:
        folder = self.plugin_folder(settings)
        key = library_key(folder.absolute())
        with self._session_factory() as session:
            protected = [root.path for root in RootRepository(session).list_roots()]
        if settings.backup_directory:
            protected.append(Path(settings.backup_directory))
        for path in protected:
            other = library_key(Path(path).absolute())
            if _inside(key, other) or _inside(other, key):
                raise PluginRefused(
                    "The plugin folder must be outside every library folder and the backup "
                    "folder. Choose another one in Settings > Plugins."
                )
        return folder

    # -- reads -------------------------------------------------------------------------------

    def list_plugins(self) -> dict[str, Any]:
        """``system.plugins.list``: every installed plugin and whether plugins can run here."""

        settings = self._settings()
        with self._session_factory() as session:
            repository = PluginRepository(session)
            plugins = repository.list_plugins()
            waiting = {
                plugin.id: len(repository.waiting_candidates(plugin.id)) for plugin in plugins
            }
        return {
            "plugins_allowed": settings.plugins_allowed,
            "developer_mode": settings.plugins_developer_mode,
            "automation_installs": settings.plugin_automation_installs,
            "plugin_folder": str(self.plugin_folder(settings)),
            "runtime": self.runtime.availability().document(),
            "reviewed_list": self._reviewed_list_status(),
            "plugins": [self._summary(plugin, waiting.get(plugin.id, 0)) for plugin in plugins],
            "count": len(plugins),
            "media_changed": False,
        }

    def get_plugin(self, plugin_id: str) -> dict[str, Any]:
        """``system.plugins.get``: one plugin, its permissions, limits and recent journal."""

        settings = self._settings()
        with self._session_factory() as session:
            repository = PluginRepository(session)
            plugin = self._required(repository, plugin_id)
            waiting = repository.waiting_candidates(plugin.id)
            entries, total = repository.journal(plugin_id=plugin.id, limit=20)
        limits = plugin_limits(plugin, settings)
        document = self._summary(plugin, len(waiting))
        document.update(
            {
                "manifest": dict(plugin.manifest),
                "reviewed": None if plugin.reviewed is None else dict(plugin.reviewed),
                "limits": {
                    "proposals_per_run": limits.proposals_per_run,
                    "proposals_per_day": limits.proposals_per_day,
                    "batch_seconds": limits.batch_seconds,
                    "memory_mb": limits.memory_mb,
                },
                "own_limits": dict(plugin.limits),
                "install_path": plugin.install_path,
                "deprecations": [],
                "journal": [entry.document() for entry in entries],
                "journal_total": total,
                "media_changed": False,
            }
        )
        return document

    def journal(
        self, *, plugin_id: str | None = None, limit: int = 100, offset: int = 0
    ) -> dict[str, Any]:
        """``system.plugins.journal``: the plugin journal, newest first."""

        if isinstance(limit, bool) or not 1 <= int(limit) <= _JOURNAL_LIMIT:
            raise PluginRefused("The journal's limit is from 1 to 500.")
        if isinstance(offset, bool) or int(offset) < 0:
            raise PluginRefused("The journal's offset is 0 or more.")
        if plugin_id is not None and not valid_plugin_id(plugin_id):
            raise PluginRefused("Name a plugin by its id, such as example-tag-tidy.")
        with self._session_factory() as session:
            entries, total = PluginRepository(session).journal(
                plugin_id=plugin_id, limit=int(limit), offset=int(offset)
            )
        return {
            "entries": [entry.document() for entry in entries],
            "total": total,
            "limit": int(limit),
            "offset": int(offset),
            "media_changed": False,
        }

    def _reviewed_list_status(self) -> dict[str, Any]:
        try:
            reviewed = self._trust.reviewed_list()
        except PluginTrustError as exc:
            return {"available": False, "reason": str(exc)}
        return {
            "available": True,
            "sequence": reviewed.sequence,
            "issued": reviewed.issued,
            "plugins": len(reviewed.plugins),
            "revocations": len(reviewed.revocations),
        }

    def _summary(self, plugin: InstalledPlugin, waiting: int) -> dict[str, Any]:
        badge = origin_badge(plugin.name, plugin.version)
        document: dict[str, Any] = {
            "id": plugin.id,
            "name": plugin.name,
            "version": plugin.version,
            "origin": plugin.origin,
            "in_development": plugin.origin == "development",
            "badge": f"{badge} \N{MIDDLE DOT} {IN_DEVELOPMENT}"
            if plugin.origin == "development"
            else badge,
            "state": plugin.state,
            "state_reason": plugin.state_reason,
            "approval": plugin.approval,
            "package_sha256": plugin.package_sha256,
            "author_key_id": plugin.author_key_id,
            "installed_at": plugin.installed_at.isoformat(),
            "updated_at": plugin.updated_at.isoformat(),
            "waiting_proposals": waiting,
        }
        try:
            manifest = manifest_from_document(plugin.manifest)
            grants = grants_from_document(plugin.grants)
        except PluginManifestError:
            document.update({"summary": None, "grants": [], "permissions": [], "contributions": []})
            return document
        document.update(
            {
                "summary": manifest.summary,
                "grants": list(grants.grant_keys()),
                "permissions": [
                    line.document() for line in permission_lines(manifest.permissions, grants)
                ],
                "contributions": [
                    {
                        "kind": item.kind,
                        "key": item.key,
                        "name": item.name,
                        "proposes": list(item.proposes),
                    }
                    for item in manifest.contributions
                ],
            }
        )
        return document

    @staticmethod
    def _required(repository: PluginRepository, plugin_id: str) -> InstalledPlugin:
        if not valid_plugin_id(plugin_id):
            raise PluginRefused("Name a plugin by its id, such as example-tag-tidy.")
        plugin = repository.get(plugin_id)
        if plugin is None:
            raise PluginRefused("No plugin with this id is installed.")
        return plugin

    @staticmethod
    def _require_automation(origin: Origin, settings: UserSettings) -> None:
        if origin == "automation" and not settings.plugin_automation_installs:
            raise PluginRefused(AUTOMATION_OFF)

    # -- confirmations -----------------------------------------------------------------------

    def _issue(
        self,
        preview: dict[str, Any],
        *,
        plugin_id: str,
        operation: ConfirmationOperation,
        binding: str,
        revision: int,
    ) -> dict[str, Any]:
        """Store a new single-use confirmation for ``preview`` and add it to the preview."""

        confirmation_id = secrets.token_hex(32)
        with self._session_factory.begin() as session:
            expires = PluginRepository(session).issue_confirmation(
                confirmation_id,
                plugin_id=plugin_id,
                operation=operation,
                binding_sha256=binding,
                revision=revision,
                at=self._clock(),
            )
        return {
            **preview,
            "preview_id": confirmation_id,
            "confirmation_id": confirmation_id,
            "confirmation_expires_at": expires.isoformat(),
        }

    @staticmethod
    def _use(
        repository: PluginRepository,
        confirmation_id: str,
        *,
        plugin_id: str,
        operation: ConfirmationOperation,
        binding: str,
        revision: int,
        at: datetime,
        consume: bool = True,
    ) -> None:
        """Use the confirmation inside the caller's write transaction (or, with ``consume``
        False, only check that it could be used), or refuse."""

        try:
            repository.use_confirmation(
                confirmation_id,
                plugin_id=plugin_id,
                operation=operation,
                binding_sha256=binding,
                revision=revision,
                at=at,
                consume=consume,
            )
        except PluginConfirmationRefused as exc:
            raise PluginRefused(str(exc)) from exc

    def _check_confirmation(
        self,
        confirmation_id: str,
        *,
        plugin_id: str,
        operation: ConfirmationOperation,
        binding: str,
        revision: int,
    ) -> None:
        """Refuse a confirmation that could not be used now, before anything is unpacked (the
        write transaction uses it, checking it again)."""

        with self._session_factory() as session:
            self._use(
                PluginRepository(session),
                confirmation_id,
                plugin_id=plugin_id,
                operation=operation,
                binding=binding,
                revision=revision,
                at=self._clock(),
                consume=False,
            )

    @staticmethod
    def _save(
        repository: PluginRepository, plugin: InstalledPlugin, *, expected_revision: int
    ) -> InstalledPlugin:
        try:
            return repository.save(plugin, expected_revision=expected_revision)
        except PluginRecordChanged as exc:
            raise PluginRefused(str(exc)) from exc

    # -- packages and trust ------------------------------------------------------------------

    def _read(self, path: Path, settings: UserSettings, folder: Path) -> PluginPackage:
        try:
            if path.is_dir():
                if not settings.plugins_developer_mode:
                    raise PluginRefused(
                        "A plugin in development installs only with developer mode on "
                        "(Settings > Plugins)."
                    )
                development = library_key((folder / "development").absolute())
                parent = library_key(path.absolute().parent)
                if parent != development:
                    raise PluginRefused(
                        "A plugin in development is a folder directly inside the plugin "
                        "folder's development folder."
                    )
                return read_development_folder(path)
            return read_package(path)
        except PluginPackageError as exc:
            raise PluginRefused(str(exc)) from exc

    def _verdict(self, package: PluginPackage) -> TrustVerdict | None:
        if package.origin == "development":
            return None
        if package.signature is None:
            raise PluginRefused("The package is not signed.")
        try:
            return evaluate_package(
                plugin_id=package.manifest.id,
                version=package.manifest.version,
                package_sha256=package.sha256,
                component_sha256=package.component_sha256,
                files_bytes=package.files_bytes,
                signature=package.signature,
                requested=package.manifest.permissions,
                reviewed=self._trust.reviewed_list(),
            )
        except PluginTrustError as exc:
            raise PluginRefused(str(exc)) from exc

    def _destination(self, package: PluginPackage, folder: Path) -> tuple[Path | None, bool]:
        """Where a reviewed package is unpacked, and whether an identical copy is already
        there (an install whose database record failed); a development plugin runs in place."""

        if package.origin == "development":
            return None, False
        destination = install_folder(folder, package.manifest.id, package.manifest.version)
        if not destination.exists():
            return destination, False
        try:
            verify_installed(destination, package.sha256)
            same = (destination / "FILES").read_bytes() == package.files_bytes
        except (PluginPackageError, OSError):
            same = False
        if not same:
            raise PluginRefused(
                "A different copy of this plugin version is already in the plugin folder."
            )
        return destination, True

    def _package_plan(
        self,
        operation: Literal["install", "update"],
        package_path: Path,
        grants: Sequence[str] | None,
        origin: Origin,
        plugin_id: str | None = None,
    ) -> _PackagePlan:
        settings = self._settings()
        self._require_automation(origin, settings)
        folder = self._checked_folder(settings)
        package = self._read(package_path, settings, folder)
        manifest = package.manifest
        with self._session_factory() as session:
            previous = PluginRepository(session).get(manifest.id)
        if operation == "install":
            if previous is not None and previous.state != "removed":
                raise PluginRefused(
                    "This plugin is already installed; preview an update or remove it first."
                )
            previous_for_plan = previous
        else:
            if plugin_id != manifest.id:
                raise PluginRefused("The package holds another plugin than the one to update.")
            if previous is None or previous.state == "removed":
                raise PluginRefused("This plugin is not installed; preview an install instead.")
            previous_for_plan = previous
        verdict = self._verdict(package)
        if operation == "update" and previous is not None:
            self._check_update(previous, package, verdict)
        requested = manifest.permissions
        if grants is None:
            chosen = (
                update_grants(grants_from_document(previous.grants), requested)
                if operation == "update" and previous is not None
                else default_grants(requested)
            )
        else:
            try:
                chosen = grants_from_keys(grants)
            except PluginManifestError as exc:
                raise PluginRefused(str(exc)) from exc
        try:
            chosen.check_within(requested)
        except PluginManifestError as exc:
            raise PluginRefused(str(exc)) from exc
        approval: Approval = verdict.entry.approval if verdict is not None else "one_at_a_time"
        limits = dict(verdict.entry.limits) if verdict is not None else {}
        destination, reuse = self._destination(package, folder)
        state_after: PluginState = (
            "enabled" if settings.plugins_allowed == "reviewed" else "disabled"
        )
        if operation == "update" and previous is not None and previous.state == "disabled":
            state_after = "disabled"
        lines = permission_lines(requested, chosen)
        previous_grants = (
            grants_from_document(previous.grants)
            if operation == "update" and previous is not None
            else PluginGrants()
        )
        previous_manifest = (
            manifest_from_document(previous.manifest)
            if operation == "update" and previous is not None
            else None
        )
        binding = {
            "operation": operation,
            "plugin": manifest.id,
            "version": manifest.version,
            "origin": package.origin,
            "package_sha256": package.sha256,
            "component_sha256": package.component_sha256,
            "manifest": manifest.document(),
            "grants": list(chosen.grant_keys()),
            "approval": approval,
            "limits": limits,
            "reviewed_list": None if verdict is None else verdict.reviewed_list.digest,
            "destination": None if destination is None else str(destination),
            "previous": None
            if previous_for_plan is None
            else [
                previous_for_plan.version,
                previous_for_plan.state,
                previous_for_plan.package_sha256,
                list(grants_from_document(previous_for_plan.grants).grant_keys()),
            ],
            "revision": 0 if previous_for_plan is None else previous_for_plan.revision,
            "state_after": state_after,
        }
        binding_digest = _confirmation(operation, binding)
        warnings = [line.warning for line in lines if line.warning and line.granted]
        if package.origin == "development":
            warnings.insert(
                0,
                "This plugin is in development: it is not on the reviewed list and nobody "
                "signed it. Its proposals carry an In development badge.",
            )
        memory = memory_needs(
            package.contents.get(COMPONENT_NAME, b""), plugin_limits_mb(settings, limits)
        )
        if memory["warning"]:
            warnings.append(str(memory["warning"]))
        preview: dict[str, Any] = {
            "operation": operation,
            "plugin": {
                "id": manifest.id,
                "name": manifest.name,
                "version": manifest.version,
                "summary": manifest.summary,
                "author": manifest.author_name,
                "license": manifest.license,
                "origin": package.origin,
                "badge": origin_badge(manifest.name, manifest.version)
                + (f" \N{MIDDLE DOT} {IN_DEVELOPMENT}" if package.origin == "development" else ""),
                "contributions": [
                    {"kind": item.kind, "key": item.key, "name": item.name}
                    for item in manifest.contributions
                ],
            },
            "package": {
                "sha256": package.sha256,
                "size_bytes": package.size,
                "component_sha256": package.component_sha256,
                "files": len(package.files),
                "author_key_id": None if package.signature is None else package.signature.key_id,
            },
            "trust": (
                {
                    "level": "in_development",
                    "reviewed": False,
                }
                if verdict is None
                else {
                    "level": "reviewed_list",
                    "reviewed": True,
                    "reviewed_list_sequence": verdict.reviewed_list.sequence,
                    "require_os_layer": verdict.entry.require_os_layer,
                }
            ),
            "permissions": [line.document() for line in lines],
            "grants": list(chosen.grant_keys()),
            "approval": approval,
            "limits": limits,
            "state_after": state_after,
            "destination": None if destination is None else str(destination),
            "warnings": warnings,
            "memory": memory,
            "changes_media": False,
            "media_changed": False,
        }
        if operation == "update" and previous is not None and previous_manifest is not None:
            before = set(_permission_keys(previous_manifest))
            after = set(_permission_keys(manifest))
            preview["previous_version"] = previous.version
            preview["permission_changes"] = {
                "requested_added": sorted(after - before),
                "requested_removed": sorted(before - after),
                "grants_kept": sorted(set(previous_grants.grant_keys()) & set(chosen.grant_keys())),
                "grants_added": sorted(
                    set(chosen.grant_keys()) - set(previous_grants.grant_keys())
                ),
                "grants_dropped": sorted(
                    set(previous_grants.grant_keys()) - set(chosen.grant_keys())
                ),
            }
        return _PackagePlan(
            package=package,
            verdict=verdict,
            grants=chosen,
            approval=approval,
            limits=limits,
            destination=destination,
            reuse_destination=reuse,
            state_after=state_after,
            previous=previous,
            binding=binding_digest,
            revision=0 if previous_for_plan is None else previous_for_plan.revision,
            preview=preview,
        )

    def _check_update(
        self, previous: InstalledPlugin, package: PluginPackage, verdict: TrustVerdict | None
    ) -> None:
        if package.origin != previous.origin:
            raise PluginRefused(
                "A plugin in development and a reviewed plugin never update each other; remove "
                "the installed one first."
            )
        manifest = package.manifest
        if package.origin == "reviewed":
            if manifest.version_key == _version_key(previous.version):
                raise PluginRefused("This version is already installed.")
            if manifest.version_key < _version_key(previous.version):
                revoked = (
                    verdict is not None
                    and verdict.reviewed_list.revocation(
                        previous.id, previous.version, previous.author_key_id
                    )
                    is not None
                )
                if not revoked:
                    raise PluginRefused(
                        "An older version is refused unless the reviewed list revoked the "
                        "installed one."
                    )
            if (
                verdict is not None
                and previous.author_key_id is not None
                and verdict.entry.author_key_id != previous.author_key_id
            ):
                raise PluginRefused(
                    "This version is signed by another author key than the installed one."
                )

    def preview_install(
        self, package_path: Path, *, grants: Sequence[str] | None = None, origin: Origin
    ) -> dict[str, Any]:
        """``system.plugins.install.preview``."""

        plan = self._package_plan("install", package_path, grants, origin)
        return self._issue(
            plan.preview,
            plugin_id=plan.package.manifest.id,
            operation="install",
            binding=plan.binding,
            revision=plan.revision,
        )

    def execute_install(
        self,
        package_path: Path,
        *,
        confirmation_id: str,
        grants: Sequence[str] | None = None,
        origin: Origin,
    ) -> dict[str, Any]:
        """``system.plugins.install.execute``: the confirmed install."""

        plan = self._package_plan("install", package_path, grants, origin)
        return self._commit_package(plan, confirmation_id, origin)

    def preview_update(
        self,
        plugin_id: str,
        package_path: Path,
        *,
        grants: Sequence[str] | None = None,
        origin: Origin,
    ) -> dict[str, Any]:
        """``system.plugins.update.preview``."""

        plan = self._package_plan("update", package_path, grants, origin, plugin_id)
        return self._issue(
            plan.preview,
            plugin_id=plan.package.manifest.id,
            operation="update",
            binding=plan.binding,
            revision=plan.revision,
        )

    def execute_update(
        self,
        plugin_id: str,
        package_path: Path,
        *,
        confirmation_id: str,
        grants: Sequence[str] | None = None,
        origin: Origin,
    ) -> dict[str, Any]:
        """``system.plugins.update.execute``: the confirmed update."""

        plan = self._package_plan("update", package_path, grants, origin, plugin_id)
        return self._commit_package(plan, confirmation_id, origin)

    def _commit_package(
        self, plan: _PackagePlan, confirmation_id: str, origin: Origin
    ) -> dict[str, Any]:
        package = plan.package
        manifest = package.manifest
        operation: ConfirmationOperation = (
            "update" if plan.preview["operation"] == "update" else "install"
        )
        self._check_confirmation(
            confirmation_id,
            plugin_id=manifest.id,
            operation=operation,
            binding=plan.binding,
            revision=plan.revision,
        )
        if plan.destination is not None and not plan.reuse_destination:
            try:
                unpack(package, plan.destination)
            except (PluginPackageError, OSError) as exc:
                raise PluginRefused(f"The plugin could not be unpacked: {exc}") from exc
        now = self._clock()
        install_path = (
            str(plan.destination) if plan.destination is not None else str(package.source)
        )
        record = InstalledPlugin(
            id=manifest.id,
            name=manifest.name,
            version=manifest.version,
            origin=package.origin,
            state=plan.state_after,
            approval=plan.approval,
            package_sha256=package.sha256,
            manifest=manifest.document(),
            grants=plan.grants.document(),
            limits=dict(plan.limits),
            installed_at=now
            if plan.previous is None or operation == "install"
            else plan.previous.installed_at,
            updated_at=now,
            author_key_id=None if plan.verdict is None else plan.verdict.entry.author_key_id,
            install_path=install_path,
            reviewed=None if plan.verdict is None else plan.verdict.entry.document(),
            files_sha256=hashlib.sha256(package.files_bytes).hexdigest(),
        )
        with self._session_factory.begin() as session:
            repository = PluginRepository(session)
            # The confirmation and the revision, inside this transaction: a grant, a revoke or
            # any other change since the preview refuses the commit.
            self._use(
                repository,
                confirmation_id,
                plugin_id=manifest.id,
                operation=operation,
                binding=plan.binding,
                revision=plan.revision,
                at=now,
            )
            record = self._save(repository, record, expected_revision=plan.revision)
            details: dict[str, Any] = {
                "package_sha256": package.sha256,
                "component_sha256": package.component_sha256,
                "grants": list(plan.grants.grant_keys()),
                "state": plan.state_after,
                "trust": "in_development" if plan.verdict is None else "reviewed_list",
            }
            if operation == "update" and plan.previous is not None:
                details["previous_version"] = plan.previous.version
                details["permission_changes"] = plan.preview.get("permission_changes", {})
            repository.append(
                plugin_id=manifest.id,
                plugin_version=manifest.version,
                event="installed" if operation == "install" else "updated",
                origin=origin,
                details=details,
                at=now,
                confirmation_id=confirmation_id,
            )
            if plan.grants.audio_with_network:
                previous_audio = (
                    plan.previous is not None
                    and operation == "update"
                    and grants_from_document(plan.previous.grants).audio_with_network
                )
                if not previous_audio:
                    repository.append(
                        plugin_id=manifest.id,
                        plugin_version=manifest.version,
                        event="audio_network_granted",
                        origin=origin,
                        details={"hosts": list(plan.grants.network)},
                        at=now,
                        confirmation_id=confirmation_id,
                    )
        result = {
            "installed" if operation == "install" else "updated": True,
            "plugin": self._summary(record, 0),
            "confirmation_id": confirmation_id,
            "destination": install_path,
            "media_changed": False,
        }
        return result

    # -- enable and disable ------------------------------------------------------------------

    def enable(self, plugin_id: str, *, origin: Origin) -> dict[str, Any]:
        """``system.plugins.enable``: check the signature, the files and the reviewed list
        again, then enable the plugin."""

        settings = self._settings()
        if settings.plugins_allowed == "off":
            raise PluginRefused(
                "Plugins are off. Choose Reviewed plugins only in Settings > Plugins."
            )
        with self._session_factory() as session:
            plugin = self._required(PluginRepository(session), plugin_id)
        if plugin.state == "removed":
            raise PluginRefused("This plugin was removed; install it again.")
        if plugin.origin == "development" and not settings.plugins_developer_mode:
            raise PluginRefused("A plugin in development runs only with developer mode on.")
        now = self._clock()
        failure: tuple[PluginState, str] | None = None
        updated = plugin
        try:
            updated = self._recheck(plugin)
        except _TrustLost as lost:
            failure = (lost.state, lost.reason)
        with self._session_factory.begin() as session:
            repository = PluginRepository(session)
            current = self._required(repository, plugin_id)
            # The record the checks ran on, grants included: any change since refuses.
            if current.revision != plugin.revision:
                raise PluginRefused("The plugin changed meanwhile. Try again.")
            if failure is not None:
                state, reason = failure
                self._save(
                    repository,
                    current.with_state(state, reason=reason, at=now),
                    expected_revision=plugin.revision,
                )
                repository.append(
                    plugin_id=plugin.id,
                    plugin_version=plugin.version,
                    event="trust_failed",
                    origin=origin,
                    details={"state": state, "reason": reason},
                    at=now,
                )
            else:
                updated = self._save(
                    repository,
                    updated.with_state("enabled", reason=None, at=now),
                    expected_revision=plugin.revision,
                )
                repository.append(
                    plugin_id=plugin.id,
                    plugin_version=plugin.version,
                    event="enabled",
                    origin=origin,
                    details={"package_sha256": updated.package_sha256},
                    at=now,
                )
        if failure is not None:
            raise PluginRefused(failure[1])
        return {"enabled": True, "plugin": self._summary(updated, 0), "media_changed": False}

    def _recheck(self, plugin: InstalledPlugin) -> InstalledPlugin:
        """The plugin's trust checked again (``_TrustLost`` when it no longer holds)."""

        try:
            manifest = manifest_from_document(plugin.manifest)
        except PluginManifestError as exc:
            raise _TrustLost(
                "needs_update", "The installed plugin's manifest is unreadable."
            ) from exc
        try:
            supported = api_supported(manifest.api)
        except PluginManifestError:
            supported = False
        if not supported:
            raise _TrustLost(
                "needs_update", "Needs an update: this version no longer speaks its plugin API."
            )
        if plugin.origin == "development":
            try:
                package = read_development_folder(Path(plugin.install_path or ""))
            except PluginPackageError as exc:
                raise PluginRefused(f"The plugin in development cannot be read: {exc}") from exc
            if package.manifest.document() != manifest.document():
                raise PluginRefused(
                    "The plugin in development changed its manifest; install it again to review "
                    "its permissions."
                )
            return replace(
                plugin,
                package_sha256=package.sha256,
                files_sha256=hashlib.sha256(package.files_bytes).hexdigest(),
                updated_at=self._clock(),
            )
        try:
            reviewed = self._trust.reviewed_list()
        except PluginTrustError as exc:
            raise PluginRefused(f"The reviewed list cannot be read: {exc}") from exc
        revocation = reviewed.revocation(plugin.id, plugin.version, plugin.author_key_id)
        if revocation is not None:
            raise _TrustLost("revoked", f"Revoked by the reviewed list: {revocation.reason}")
        entry = reviewed.entry(plugin.id, plugin.version)
        if entry is None or entry.package_sha256 != plugin.package_sha256:
            raise _TrustLost("revoked", "This plugin version is no longer on the reviewed list.")
        try:
            verify_installed(
                Path(plugin.install_path or ""),
                plugin.package_sha256,
                files_sha256=plugin.files_sha256,
            )
        except PluginPackageError as exc:
            raise PluginRefused(f"{exc} Remove the plugin and install it again.") from exc
        return plugin

    def disable(self, plugin_id: str, *, origin: Origin) -> dict[str, Any]:
        """``system.plugins.disable``: the plugin stops at its next batch; everything stays."""

        now = self._clock()
        with self._session_factory.begin() as session:
            repository = PluginRepository(session)
            plugin = self._required(repository, plugin_id)
            if plugin.state == "removed":
                raise PluginRefused("This plugin was removed.")
            if plugin.state != "disabled":
                new_state: PluginState = "disabled" if plugin.state == "enabled" else plugin.state
                saved = self._save(
                    repository,
                    plugin.with_state(new_state, reason=plugin.state_reason, at=now),
                    expected_revision=plugin.revision,
                )
                repository.append(
                    plugin_id=plugin.id,
                    plugin_version=plugin.version,
                    event="disabled",
                    origin=origin,
                    details={"previous_state": plugin.state},
                    at=now,
                )
                plugin = saved
        return {"disabled": True, "plugin": self._summary(plugin, 0), "media_changed": False}

    # -- permissions -------------------------------------------------------------------------

    def _permission_plan(
        self, plugin_id: str, grants: Iterable[str], origin: Origin
    ) -> _PermissionPlan:
        settings = self._settings()
        with self._session_factory() as session:
            plugin = self._required(PluginRepository(session), plugin_id)
        if plugin.state == "removed":
            raise PluginRefused("This plugin was removed.")
        try:
            manifest = manifest_from_document(plugin.manifest)
            current = grants_from_document(plugin.grants)
            chosen = grants_from_keys(grants)
            chosen.check_within(manifest.permissions)
        except PluginManifestError as exc:
            raise PluginRefused(str(exc)) from exc
        added = tuple(sorted(set(chosen.grant_keys()) - set(current.grant_keys())))
        removed = tuple(sorted(set(current.grant_keys()) - set(chosen.grant_keys())))
        if added:
            self._require_automation(origin, settings)
        binding = {
            "operation": "permissions",
            "plugin": plugin.id,
            "version": plugin.version,
            "package_sha256": plugin.package_sha256,
            "revision": plugin.revision,
            "current": list(current.grant_keys()),
            "grants": list(chosen.grant_keys()),
        }
        binding_digest = _confirmation("permissions", binding)
        warnings = []
        if AUDIO_WITH_NETWORK in added:
            warnings.append(audio_network_warning(chosen.network))
        preview = {
            "plugin": {"id": plugin.id, "name": plugin.name, "version": plugin.version},
            "permissions": [
                line.document() for line in permission_lines(manifest.permissions, chosen)
            ],
            "grants": list(chosen.grant_keys()),
            "added": list(added),
            "removed": list(removed),
            "needs_confirmation": bool(added),
            "warnings": warnings,
            "media_changed": False,
        }
        return _PermissionPlan(plugin, current, chosen, added, removed, binding_digest, preview)

    def preview_permissions(
        self, plugin_id: str, grants: Iterable[str], *, origin: Origin
    ) -> dict[str, Any]:
        """``system.plugins.permissions.preview``."""

        plan = self._permission_plan(plugin_id, grants, origin)
        return self._issue(
            plan.preview,
            plugin_id=plan.plugin.id,
            operation="permissions",
            binding=plan.binding,
            revision=plan.plugin.revision,
        )

    def set_permissions(
        self,
        plugin_id: str,
        grants: Iterable[str],
        *,
        confirmation_id: str | None = None,
        origin: Origin,
    ) -> dict[str, Any]:
        """``system.plugins.permissions.set``: a grant needs its preview's confirmation, used
        once and only for the plugin's revision it was given for; a revoke alone needs none
        (and raises the revision, so an earlier grant's confirmation never applies again)."""

        plan = self._permission_plan(plugin_id, grants, origin)
        if plan.added and confirmation_id is None:
            raise PluginRefused(
                "Granting a permission needs the confirmation of its preview. Preview again."
            )
        now = self._clock()
        with self._session_factory.begin() as session:
            repository = PluginRepository(session)
            current = self._required(repository, plugin_id)
            if current.revision != plan.plugin.revision:
                raise PluginRefused("The plugin or its permissions changed. Preview again.")
            if confirmation_id is not None:
                self._use(
                    repository,
                    confirmation_id,
                    plugin_id=current.id,
                    operation="permissions",
                    binding=plan.binding,
                    revision=plan.plugin.revision,
                    at=now,
                )
            self._save(
                repository,
                replace(current, grants=plan.grants.document(), updated_at=now),
                expected_revision=plan.plugin.revision,
            )
            plain_added = [key for key in plan.added if key != AUDIO_WITH_NETWORK]
            plain_removed = [key for key in plan.removed if key != AUDIO_WITH_NETWORK]
            for event, keys in (("granted", plain_added), ("revoked", plain_removed)):
                if keys:
                    repository.append(
                        plugin_id=current.id,
                        plugin_version=current.version,
                        event=event,
                        origin=origin,
                        details={"grants": keys},
                        at=now,
                        confirmation_id=confirmation_id,
                    )
            if AUDIO_WITH_NETWORK in plan.added:
                repository.append(
                    plugin_id=current.id,
                    plugin_version=current.version,
                    event="audio_network_granted",
                    origin=origin,
                    details={"hosts": list(plan.grants.network)},
                    at=now,
                    confirmation_id=confirmation_id,
                )
            if AUDIO_WITH_NETWORK in plan.removed:
                repository.append(
                    plugin_id=current.id,
                    plugin_version=current.version,
                    event="audio_network_revoked",
                    origin=origin,
                    details={"hosts": list(plan.current.network)},
                    at=now,
                    confirmation_id=confirmation_id,
                )
        return {
            "grants": list(plan.grants.grant_keys()),
            "added": list(plan.added),
            "removed": list(plan.removed),
            "media_changed": False,
        }

    # -- removal -----------------------------------------------------------------------------

    def _removal_plan(self, plugin_id: str) -> _RemovalPlan:
        settings = self._settings()
        with self._session_factory() as session:
            repository = PluginRepository(session)
            plugin = self._required(repository, plugin_id)
            waiting = tuple(
                candidate for candidate, _inventory in repository.waiting_candidates(plugin.id)
            )
        if plugin.state == "removed":
            raise PluginRefused("This plugin is already removed.")
        withdraw = settings.plugin_removal_proposals == "withdraw"
        binding = {
            "operation": "remove",
            "plugin": plugin.id,
            "version": plugin.version,
            "package_sha256": plugin.package_sha256,
            "revision": plugin.revision,
            "state": plugin.state,
            "waiting": list(waiting),
            "withdraw": withdraw,
            "install_path": plugin.install_path,
        }
        binding_digest = _confirmation("remove", binding)
        preview = {
            "plugin": {"id": plugin.id, "name": plugin.name, "version": plugin.version},
            "waiting_proposals": len(waiting),
            "withdraw_proposals": withdraw,
            "folder": plugin.install_path,
            "folder_destination": (
                "kept where it is (a plugin in development)"
                if plugin.origin == "development"
                else str(_recovery_root(plugin, self.plugin_folder(settings)) / plugin.id)
            ),
            "keeps_history": True,
            "media_changed": False,
        }
        return _RemovalPlan(plugin, waiting, withdraw, binding_digest, preview)

    def preview_remove(self, plugin_id: str, *, origin: Origin) -> dict[str, Any]:
        """``system.plugins.remove.preview``."""

        del origin  # removing never needs automation installs: it takes power away
        plan = self._removal_plan(plugin_id)
        return self._issue(
            plan.preview,
            plugin_id=plan.plugin.id,
            operation="remove",
            binding=plan.binding,
            revision=plan.plugin.revision,
        )

    def execute_remove(
        self, plugin_id: str, *, confirmation_id: str, origin: Origin
    ) -> dict[str, Any]:
        """``system.plugins.remove.execute``: move the package to managed recovery, withdraw
        its waiting proposals (when the setting says so) and keep its history."""

        plan = self._removal_plan(plugin_id)
        self._check_confirmation(
            confirmation_id,
            plugin_id=plan.plugin.id,
            operation="remove",
            binding=plan.binding,
            revision=plan.plugin.revision,
        )
        plugin = plan.plugin
        now = self._clock()
        recovered: str | None = plugin.install_path
        if plugin.origin == "reviewed" and plugin.install_path:
            source = Path(plugin.install_path)
            if source.exists():
                target = (
                    _recovery_root(plugin, self.plugin_folder())
                    / plugin.id
                    / f"{plugin.version}-{now.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:8]}"
                )
                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    os.rename(source, target)
                except OSError as exc:
                    raise PluginRefused(
                        f"The plugin's folder could not be moved to managed recovery: {exc}"
                    ) from exc
                recovered = str(target)
        # Its own sandbox profile goes with it (Windows: its AppContainer profile; best
        # effort, never blocking the removal).
        forget = getattr(self.runtime, "forget", None)
        profile_removed = bool(forget(plugin.id)) if callable(forget) else False
        withdrawn = 0
        with self._session_factory.begin() as session:
            repository = PluginRepository(session)
            current = self._required(repository, plugin_id)
            self._use(
                repository,
                confirmation_id,
                plugin_id=current.id,
                operation="remove",
                binding=plan.binding,
                revision=plan.plugin.revision,
                at=now,
            )
            if plan.withdraw:
                withdrawn = IdentificationReviewRepository(session).withdraw_plugin_candidates(
                    current.provider
                )
            self._save(
                repository,
                replace(
                    current,
                    state="removed",
                    state_reason=None,
                    install_path=recovered,
                    updated_at=now,
                ),
                expected_revision=plan.plugin.revision,
            )
            repository.append(
                plugin_id=current.id,
                plugin_version=current.version,
                event="removed",
                origin=origin,
                details={
                    "recovery_folder": recovered,
                    "withdraw_proposals": plan.withdraw,
                    "sandbox_profile_removed": profile_removed,
                },
                at=now,
                confirmation_id=confirmation_id,
            )
            if withdrawn:
                repository.append(
                    plugin_id=current.id,
                    plugin_version=current.version,
                    event="proposals_withdrawn",
                    origin=origin,
                    details={"withdrawn": withdrawn},
                    at=now,
                    confirmation_id=confirmation_id,
                )
        return {
            "removed": True,
            "plugin_id": plugin.id,
            "version": plugin.version,
            "recovery_folder": recovered,
            "withdrawn_proposals": withdrawn,
            "kept_proposals": 0 if plan.withdraw else len(plan.waiting),
            "sandbox_profile_removed": profile_removed,
            "media_changed": False,
        }

    # -- the plugin sandbox ------------------------------------------------------------------

    def preview_sandbox_removal(self) -> dict[str, Any]:
        """``system.plugins.sandbox.preview``: every plugin AppContainer profile the app made
        and the plugin-host runtime folder, with a ``confirmation_id``; nothing changes."""

        return sandbox_preview(runtime_folder(self._data_dir))

    def remove_sandbox(self, *, confirmation_id: str) -> dict[str, Any]:
        """``system.plugins.sandbox.remove``: remove what the preview listed. Taking nothing
        from a plugin, it is never refused by Automation may install plugins; the next plugin
        start makes the sandbox again."""

        try:
            result = sandbox_remove(runtime_folder(self._data_dir), confirmation_id=confirmation_id)
        except SandboxRemovalRefused as exc:
            raise PluginRefused(str(exc)) from exc
        forget_all = getattr(self.runtime, "forget_all", None)
        if callable(forget_all):
            forget_all()
        return result


class _TrustLost(Exception):
    """A plugin's trust no longer holds: the state it moves to and why."""

    def __init__(self, state: PluginState, reason: str) -> None:
        super().__init__(reason)
        self.state = state
        self.reason = reason


def _recovery_root(plugin: InstalledPlugin, folder: Path) -> Path:
    """The ``removed`` folder beside the plugin's own ``installed`` folder (the same volume, so
    the move is a rename), else the current plugin folder's."""

    if plugin.install_path:
        installed = Path(plugin.install_path)
        if len(installed.parents) >= 3 and installed.parents[1].name == "installed":
            return installed.parents[2] / "removed"
    return folder / "removed"


def plugin_limits_mb(settings: UserSettings, limits: Mapping[str, int]) -> int:
    """The Memory per plugin a plugin gets: the setting, lowered by its reviewed limit."""

    reviewed = limits.get("memory_mb")
    memory = int(settings.plugin_memory_limit_mb)
    if isinstance(reviewed, int) and not isinstance(reviewed, bool):
        memory = min(memory, max(1, reviewed))
    return memory


def _version_key(version: str) -> tuple[int, int, int]:
    major, minor, patch = (int(part) for part in version.split("."))
    return major, minor, patch


def _permission_keys(manifest: PluginManifest) -> tuple[str, ...]:
    permissions = manifest.permissions
    keys = [f"library_metadata:{permissions.library_metadata}"]
    if permissions.read_audio:
        keys.append("read_audio")
    keys += [f"network:{host}" for host in permissions.network]
    keys += [f"propose_tags:{name}" for name in permissions.propose_tags]
    if permissions.propose_covers:
        keys.append("propose_covers")
    if permissions.write_reports:
        keys.append("write_reports")
    return tuple(keys)


__all__ = ["AUTOMATION_OFF", "IN_DEVELOPMENT", "Origin", "PluginRefused", "PluginService"]
