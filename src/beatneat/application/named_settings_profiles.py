"""Named, portable snapshots stored in the app's non-secret settings repository."""

from __future__ import annotations

import hashlib
import json
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application import rule_conflicts
from beatneat.application.settings_profile import (
    _MACHINE_LOCAL_FIELDS,
    _MAXIMUM_PROFILE_BYTES,
    SettingsProfileChange,
    SettingsProfileError,
    SettingsProfileService,
    _unique_object,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.models import AppSettingModel
from beatneat.db.settings_repository import UserSettingsRepository

_PREFIX: Final = "named-profile-v1:"
_ACTIVE_KEY: Final = "named-profile-active-v1"
_MAX_PROFILES: Final = 64
_MAX_NAME_LENGTH: Final = 80
_DEFAULTS: Final = UserSettings()


@dataclass(frozen=True, slots=True)
class NamedSettingsProfile:
    name: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class NamedProfileLoadPreview:
    profile: NamedSettingsProfile
    settings: UserSettings
    changes: tuple[SettingsProfileChange, ...]
    confirmation_id: str
    warnings: tuple[str, ...] = ()
    musicbrainz_left_off: bool = False


@dataclass(frozen=True, slots=True)
class NamedProfilesReport:
    profiles: tuple[NamedSettingsProfile, ...]
    active: NamedSettingsProfile | None
    compared: NamedSettingsProfile | None
    changed_from_profile: tuple[str, ...]


def _name(value: str) -> str:
    name = unicodedata.normalize("NFC", value).strip()
    if (
        not name
        or len(name) > _MAX_NAME_LENGTH
        or any(unicodedata.category(character).startswith("C") for character in value)
    ):
        raise SettingsProfileError(f"Use a profile name of 1 to {_MAX_NAME_LENGTH} characters.")
    return name


def _key(name: str) -> str:
    folded = unicodedata.normalize("NFKC", _name(name)).casefold()
    return _PREFIX + hashlib.sha256(folded.encode()).hexdigest()[:32]


class NamedProfileRepository:
    """Stores portable documents and the chosen baseline in the caller's transaction."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def _records(self) -> list[AppSettingModel]:
        records = self._session.scalars(
            select(AppSettingModel)
            .where(AppSettingModel.key.startswith(_PREFIX))
            .limit(_MAX_PROFILES + 1)
        )
        return list(records)

    @staticmethod
    def _read(record: AppSettingModel) -> tuple[NamedSettingsProfile, object]:
        try:
            if len(record.value.encode("utf-8")) > _MAXIMUM_PROFILE_BYTES:
                raise ValueError("profile is too large")
            value = json.loads(record.value, object_pairs_hook=_unique_object)
            if not isinstance(value, dict) or set(value) != {"name", "profile"}:
                raise ValueError("invalid profile")
            name = value["name"]
            if not isinstance(name, str) or _key(name) != record.key:
                raise ValueError("invalid profile name")
        except (ValueError, TypeError, UnicodeError) as exc:
            raise SettingsProfileError("A saved profile is unreadable.") from exc
        when = record.updated_at
        when = when.replace(tzinfo=UTC) if when.tzinfo is None else when
        return NamedSettingsProfile(name, when), value["profile"]

    def list(self) -> tuple[NamedSettingsProfile, ...]:
        return tuple(
            sorted(
                (self._read(record)[0] for record in self._records()),
                key=lambda p: p.name.casefold(),
            )
        )

    def get(self, name: str) -> tuple[NamedSettingsProfile, object]:
        record = self._session.get(AppSettingModel, _key(name))
        if record is None:
            raise SettingsProfileError("That saved profile could not be found.")
        return self._read(record)

    def save(self, name: str, settings: UserSettings) -> NamedSettingsProfile:
        name = _name(name)
        key = _key(name)
        if self._session.get(AppSettingModel, key) is not None:
            raise SettingsProfileError("A profile with that name already exists.")
        if len(self._records()) >= _MAX_PROFILES:
            raise SettingsProfileError("The saved profiles list is full.")
        body = {
            "name": name,
            "profile": SettingsProfileService.portable_document(settings),
        }
        encoded = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > _MAXIMUM_PROFILE_BYTES:
            raise SettingsProfileError("The settings profile is too large.")
        now = datetime.now(UTC)
        self._session.add(AppSettingModel(key=key, value=encoded, updated_at=now))
        return NamedSettingsProfile(name, now)

    def active(self) -> NamedSettingsProfile | None:
        active = self._session.get(AppSettingModel, _ACTIVE_KEY)
        return None if active is None else self.get(active.value)[0]

    def set_active(self, name: str | None) -> None:
        active = self._session.get(AppSettingModel, _ACTIVE_KEY)
        if name is None:
            if active is not None:
                self._session.delete(active)
            return
        profile, _payload = self.get(name)
        if active is None:
            active = AppSettingModel(key=_ACTIVE_KEY)
            self._session.add(active)
        active.value = profile.name
        active.updated_at = datetime.now(UTC)


class NamedSettingsProfiles:
    """Save a snapshot, compare settings or apply an exact preview to saved preferences."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    def list(self) -> tuple[NamedSettingsProfile, ...]:
        with self._session_factory() as session:
            return NamedProfileRepository(session).list()

    def active(self) -> NamedSettingsProfile | None:
        with self._session_factory() as session:
            return NamedProfileRepository(session).active()

    def baseline(self, name: str | None = None) -> tuple[NamedSettingsProfile, UserSettings] | None:
        with self._session_factory() as session:
            profiles = NamedProfileRepository(session)
            selected = profiles.get(name)[0] if name is not None else profiles.active()
            if selected is None:
                return None
            _profile, payload = profiles.get(selected.name)
            baseline = SettingsProfileService().comparison_settings(payload)
            return selected, baseline

    def report(self, name: str | None = None) -> NamedProfilesReport:
        with self._session_factory() as session:
            repository = NamedProfileRepository(session)
            active = repository.active()
            compared = repository.get(name)[0] if name is not None else active
            changes: tuple[str, ...] = ()
            if compared is not None:
                _profile, payload = repository.get(compared.name)
                baseline = SettingsProfileService().comparison_settings(payload)
                current = UserSettingsRepository(session).load()
                changes = differing_settings(current, baseline)
            return NamedProfilesReport(repository.list(), active, compared, changes)

    def drift(
        self, name: str | None = None, *, current: UserSettings | None = None
    ) -> tuple[str, ...]:
        baseline = self.baseline(name)
        if baseline is None:
            return ()
        if current is None:
            with self._session_factory() as session:
                current = UserSettingsRepository(session).load()
        return differing_settings(current, baseline[1])

    def save(self, name: str, settings: UserSettings | None = None) -> NamedSettingsProfile:
        with self._session_factory.begin() as session:
            current = settings if settings is not None else UserSettingsRepository(session).load()
            return NamedProfileRepository(session).save(name, current)

    def preview_load(
        self, name: str, *, current: UserSettings | None = None
    ) -> NamedProfileLoadPreview:
        with self._session_factory() as session:
            source = current if current is not None else UserSettingsRepository(session).load()
            return self._preview(
                NamedProfileRepository(session),
                name,
                source,
                mirror_unread=UserSettingsRepository(session).mirror_unread(),
            )

    def load(self, name: str, confirmation: str) -> NamedProfileLoadPreview:
        with self._session_factory.begin() as session:
            settings = UserSettingsRepository(session)
            profiles = NamedProfileRepository(session)
            # 0.8.64 (T1019): read the settings inside this load's write transaction, so a
            # setting another client saves at the same moment is not undone by the load.
            settings.lock_for_update()
            current = settings.load()
            preview = self._preview(profiles, name, current, mirror_unread=settings.mirror_unread())
            if confirmation != preview.confirmation_id:
                raise SettingsProfileError(
                    "The settings changed. Preview loading the profile again."
                )
            conflict = rule_conflicts.check_update(current, preview.settings)
            if conflict.refused:
                raise SettingsProfileError(conflict.refusal_message())
            if current != preview.settings:
                settings.save(preview.settings)
            active = profiles.active()
            if active is None or active.name != preview.profile.name:
                profiles.set_active(preview.profile.name)
            return preview

    @staticmethod
    def _preview(
        profiles: NamedProfileRepository,
        name: str,
        current: UserSettings,
        *,
        mirror_unread: bool,
    ) -> NamedProfileLoadPreview:
        profile, payload = profiles.get(name)
        checked = SettingsProfileService().preview_document(
            payload, current, mirror_unread=mirror_unread
        )
        active = profiles.active()
        intent = {
            "operation": "load-named-settings-profile",
            "current_baseline": active.name if active is not None else None,
            "before": current.model_dump(mode="json"),
            "after": checked.settings.model_dump(mode="json"),
            "name": profile.name,
            "created_at": profile.created_at.isoformat(),
        }
        confirmation = hashlib.sha256(json.dumps(intent, sort_keys=True).encode()).hexdigest()
        return NamedProfileLoadPreview(
            profile,
            checked.settings,
            checked.changes,
            confirmation,
            checked.warnings,
            checked.musicbrainz_left_off,
        )


def differing_settings(settings: UserSettings, baseline: UserSettings) -> tuple[str, ...]:
    """Portable settings compare with the named profile, local values with today's defaults."""

    return tuple(
        field
        for field in UserSettings.model_fields
        if getattr(settings, field)
        != getattr(_DEFAULTS if field in _MACHINE_LOCAL_FIELDS else baseline, field)
    )
