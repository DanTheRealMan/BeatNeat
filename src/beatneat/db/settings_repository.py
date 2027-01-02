"""Persistence for validated, non-secret user preferences."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from collections.abc import Mapping
from contextlib import closing, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import Connection, Integer, String, cast, event, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session, SessionTransaction

from beatneat.application.startup_timings import MAX_SCREEN_SEQUENCE, save_screen_hint
from beatneat.config import (
    HOME_SECTION_LABELS,
    HomeSection,
    RetiredSettingValue,
    UserSettings,
    retired_setting_values,
)
from beatneat.db import sqlite_library
from beatneat.db.compressed_text import set_compression_enabled
from beatneat.db.inbox_repository import end_removed_folders
from beatneat.db.models import AppSettingModel
from beatneat.db.saved_settings import USER_SETTINGS_KEY as USER_SETTINGS_KEY
from beatneat.db.sqlite_uri import sqlite_file_uri
from beatneat.db.unread_settings import (
    SAFE_VALUES,
    UNREADABLE_DOCUMENT_KEY,
    ReadableSettings,
    UnreadSettings,
    readable_settings,
)
from beatneat.domain.analytics import junk_genres_of
from beatneat.platform_paths import DATABASE_FILE_NAME, managed_path

_MARKS = "user-settings-unread-marks-v1"
PLEX_VERIFICATION_KEY = "plex-verification-v1"
# 0.8.62 hardening (T0976): Review in a browser's authorization revision (see
# browser_review_sessions_end). It is not a setting: no profile, export or form carries it.
BROWSER_REVIEW_AUTHORIZATION_KEY = "browser-review-authorization-v1"
# 0.9.11: when "Recipe on new songs" was switched on (``db/new_song_repository``).
SOUND_NEW_SONGS_SINCE_KEY = "sound-new-songs-since"
_EXPLICIT_LEGACY_HOME_ORDER_KEY = "home-sections-explicit-legacy-order"
# The former default order as it reads since 0.8.59, which leaves out the retired Waiting for
# you strip ("queues", config.RETIRED_HOME_SECTIONS).
_LEGACY_HOME_SECTION_ORDER: tuple[HomeSection, ...] = (
    "figures",
    "quality",
    "configuration",
    "decisions",
    "jobs",
    "activity",
)


def junk_genres_in(session: Session) -> tuple[str, ...]:
    """The junk genres the saved settings name (``junk_genres``), else the default list."""

    try:
        # A quality check can run during writer takeover. Only the settings refresh
        # should apply process-wide changes.
        settings: object = UserSettingsRepository(session).read()
    except ValueError:  # a settings document this version cannot read: the default list
        settings = None
    return junk_genres_of(settings)


def plex_configuration_signature(settings: UserSettings) -> tuple[str, str, str, str, str]:
    """Return the normalized non-secret fields that define one tested Plex setup."""

    return (
        settings.plex_server_url.strip().rstrip("/"),
        (settings.plex_credential_ref or "").strip(),
        (settings.plex_library_key or "").strip(),
        (settings.plex_windows_root or "").strip(),
        (settings.plex_server_root or "").strip(),
    )


def plex_configuration_digest(configuration: tuple[str, str, str, str, str]) -> str:
    """Return a non-reversible identity for one complete saved Plex configuration."""

    if any(not value.strip() for value in configuration):
        raise ValueError("A verified Plex configuration must be complete.")
    payload = json.dumps(configuration, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# The settings ``_apply_process_settings`` gives this process's database layer.
PROCESS_SETTINGS_FIELDS: Final = ("database_compression", "worker_processes", "nas_read_lanes")


@dataclass(frozen=True, slots=True)
class SettingsMerge:
    """One save's changes applied to the committed settings document (0.8.64).

    ``settings``: what is saved. ``changed``: the fields the saving window changed from the copy
    it last read or saved. ``replaced``: of those, the ones saved with another value elsewhere
    since then (the window's value wins). ``kept``: fields saved elsewhere since then that the
    window did not change (their committed values stay).
    """

    settings: UserSettings
    changed: tuple[str, ...]
    replaced: tuple[str, ...]
    kept: tuple[str, ...]


def merge_settings(
    base: UserSettings, edited: UserSettings, committed: UserSettings
) -> SettingsMerge:
    """Apply what ``edited`` changed from ``base`` to ``committed`` (field by field).

    Each field holds one validated value, so the merged document needs no new validation; a
    field another save changed meanwhile and the window did not keeps the committed value.
    """

    changed: list[str] = []
    replaced: list[str] = []
    kept: list[str] = []
    for field in sorted(UserSettings.model_fields):
        before = getattr(base, field)
        mine = getattr(edited, field)
        theirs = getattr(committed, field)
        if (
            field == "musicbrainz_enabled"
            and mine
            and not before
            and edited.musicbrainz_mirror_url
            and edited.musicbrainz_mirror_url == base.musicbrainz_mirror_url
            and not committed.musicbrainz_mirror_url
        ):
            # The address disappeared while the window was open. The person saw a
            # private address, so this switch cannot authorise the public service.
            kept.append(field)
            continue
        if mine != before:
            changed.append(field)
            if theirs != before and theirs != mine:
                replaced.append(field)
        elif theirs != before:
            kept.append(field)
    settings = (
        committed.model_copy(update={field: getattr(edited, field) for field in changed})
        if changed
        else committed
    )
    return SettingsMerge(settings, tuple(changed), tuple(replaced), tuple(kept))


def _managed_folders(
    settings: UserSettings, *, stored: Mapping[str, object] | None = None
) -> UserSettings:
    """Resolve old paths for use, preserving their spelling across unrelated saves."""
    changes = {}
    for key in ("backup_directory", "plugin_folder"):
        value = getattr(settings, key)
        original = stored.get(key) if stored is not None else value
        if not isinstance(original, str) or not original:
            continue
        path = Path(original)
        active = managed_path(path)
        if active == path:
            continue
        if stored is None:
            changes[key] = str(active)
        elif value == str(active):
            changes[key] = original
    return settings.model_copy(update=changes) if changes else settings


class UserSettingsRepository:
    """Read and write the single versioned operational settings document."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def load(self) -> UserSettings:
        """Return saved settings or privacy-preserving defaults, and apply this process's
        database settings (``_apply_process_settings``) from them."""

        settings = self.read()
        _apply_process_settings(settings)
        return settings

    def read(self) -> UserSettings:
        """The saved settings as ``load`` returns them, without applying anything to this
        process (0.8.64: a window that took over writing compares them with its own first).

        The stored row is read again even when this session read it before
        (``populate_existing``), so a read after ``lock_for_update`` sees what is committed.
        """

        model = self._session.scalar(
            select(AppSettingModel)
            .where(AppSettingModel.key == USER_SETTINGS_KEY)
            .execution_options(populate_existing=True)
        )
        return self.parse(None if model is None else model.value)

    def parse(self, document: str | None) -> UserSettings:
        """The settings of one saved ``document`` (None: nothing is saved), as ``read`` returns
        them. For a caller that has read the document itself (``application/lookup_consent``).
        What this version can't read gives way (``db/unread_settings``)."""

        settings = readable_settings(document).settings()
        # Earlier settings documents saved the full default order even without customization.
        if (
            tuple(settings.home_sections) == _LEGACY_HOME_SECTION_ORDER
            and self._session.get(AppSettingModel, _EXPLICIT_LEGACY_HOME_ORDER_KEY) is None
        ):
            settings = settings.model_copy(update={"home_sections": list(HOME_SECTION_LABELS)})
        return _managed_folders(settings)

    def unread(self) -> UnreadSettings | None:
        """What the saved document holds that this version can't read (0.9.12)."""

        document = self._session.scalar(
            select(AppSettingModel.value).where(AppSettingModel.key == USER_SETTINGS_KEY)
        )
        problem = readable_settings(document).problem
        marks = self._marks()
        if not marks:
            return problem
        problem = problem or UnreadSettings()
        return UnreadSettings(
            unknown=problem.unknown,
            replaced={
                **{k: "careful" for k, v in marks.items() if v == "careful"},
                **problem.replaced,
            },
            document=problem.document,
            kept_lists=tuple(k for k, v in marks.items() if v == "list"),
        )

    def lock_for_update(self) -> None:
        """Begin this session's write transaction before the document is read (0.8.64).

        The database driver begins a transaction only at a write, so a document read first and
        saved afterwards could be replaced in between by another save, which this save would then
        undo. A write that changes nothing (it may match no row) takes SQLite's write lock first,
        after the writer lease's check that every write passes: the ``read`` that follows sees the
        committed document, and no other save commits before this one.
        """

        self._session.execute(
            update(AppSettingModel)
            .where(AppSettingModel.key == USER_SETTINGS_KEY)
            .values(key=AppSettingModel.key)
            .execution_options(synchronize_session=False)
        )

    def save_changes(
        self,
        base: UserSettings | None,
        edited: UserSettings,
        *,
        chosen: frozenset[str] = frozenset(),
    ) -> SettingsMerge:
        """Save the fields ``edited`` changed from ``base`` onto the committed document (0.8.64).

        ``base`` is the copy the saving window last read or saved; ``None`` (settings the window
        did not read from the database) makes every field that differs from the committed
        document its own. The read and the save are one write transaction. Returns the merge;
        its ``settings`` are what was saved.
        """

        self.lock_for_update()
        committed = self.read()
        merge = merge_settings(committed if base is None else base, edited, committed)
        self.save(merge.settings, chosen=chosen.difference(merge.kept))
        return merge

    def convert_retired_values(self) -> tuple[RetiredSettingValue, ...]:
        """Save the stored document again after retiring settings or moving credentials.

        Loading already reads such a choice as its replacement (``RETIRED_SETTING_VALUES``);
        this writes the converted document, so the conversion happens once, and returns what
        it converted (nothing when the document holds no retired choice or is unreadable)."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == USER_SETTINGS_KEY)
        )
        if model is None:
            return ()
        try:
            stored = json.loads(model.value)
        except (TypeError, ValueError):
            return ()
        retired = retired_setting_values(stored)
        jriver = stored.get("media_server_jriver") if isinstance(stored, dict) else None
        if not retired and not (isinstance(jriver, dict) and "username" in jriver):
            return ()
        # The document as every reader sees it (load converts it), saved once.
        self.save(self.load())
        return retired

    def mirror_unread(self) -> bool:
        """Whether the address of a private MusicBrainz mirror is saved and can't be read.

        Until it is entered again, only the person's own switch may send lookups to the public
        service. A profile holds no address (it belongs to one computer), so it can't decide.
        """
        problem = self.unread()
        return problem is not None and (
            bool(problem.document) or "musicbrainz_mirror_url" in problem.replaced
        )

    def save(self, settings: UserSettings, *, chosen: frozenset[str] = frozenset()) -> None:
        """Upsert validated settings without accepting raw credential fields.

        0.8.62 hardening (T0976): a save that ends Review in a browser's sessions (a changed
        mode, Control jobs from browser Review turned off, or a change to an enabled Apply
        policy) increases its authorization revision
        in the same transaction, so a running server ends them even if it never read the
        settings in between.

        0.8.64 (T1015c): once the save commits, the start-up window's hint beside the database
        follows it (:func:`_remember_screen_choices`). Its sequence is assigned in the same
        transaction. The timestamp can repeat or go backwards.

        0.9.12: what this version could not read stays in the document as it was, unless
        ``settings`` holds another choice for it (``db/unread_settings``).
        """
        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == USER_SETTINGS_KEY)
        )
        readable = readable_settings(None if model is None else model.value)
        kept = self._kept_as_saved(model, readable, settings, chosen)
        # From here on the document as this version read it: what it could not read decided
        # nothing.
        stored = _json_object(readable.text)
        before = _browser_review_authority(stored)
        if model is None:
            model = AppSettingModel(key=USER_SETTINGS_KEY)
            self._session.add(model)
        managed = _managed_folders(settings, stored=stored)
        if kept:
            values = managed.model_dump(mode="json")
            values.update(kept)
            model.value = json.dumps(values, separators=(",", ":"))
        else:
            model.value = managed.model_dump_json()
        model.updated_at = datetime.now(UTC)
        # 0.9.13: the permission of an Inbox folder ends with the folder. Added again later, the
        # folder prepares only, whoever changed the list.
        end_removed_folders(self._session, stored.get("intake_folders"), settings.intake_folders)
        saved = settings.model_dump(include=_BROWSER_AUTHORITY_FIELDS)
        after = _browser_review_authority(saved)
        existing_apply = _browser_apply_policy(stored)
        if browser_review_sessions_end(before, after) or (
            existing_apply is not None and existing_apply != _browser_apply_policy(saved)
        ):
            self._advance_browser_review_authorization(model.updated_at)
        if (
            tuple(settings.home_sections) == _LEGACY_HOME_SECTION_ORDER
            and self._session.get(AppSettingModel, _EXPLICIT_LEGACY_HOME_ORDER_KEY) is None
        ):
            self._session.add(
                AppSettingModel(
                    key=_EXPLICIT_LEGACY_HOME_ORDER_KEY, value="true", updated_at=model.updated_at
                )
            )
        if settings.sound_new_songs != "no" and stored.get("sound_new_songs", "no") == "no":
            # 0.9.11: a sound recipe takes only the songs that come from now on.
            since = self._session.get(AppSettingModel, SOUND_NEW_SONGS_SINCE_KEY)
            if since is None:
                since = AppSettingModel(key=SOUND_NEW_SONGS_SINCE_KEY)
                self._session.add(since)
            since.value, since.updated_at = model.updated_at.isoformat(), model.updated_at
        self._session.flush()
        if (
            settings.plex_sync_mode == "prepare" or stored.get("plex_sync_mode") == "prepare"
        ) and any(
            stored.get(key) != getattr(settings, key)
            for key in (
                "plex_sync_mode",
                "plex_enabled",
                "plex_server_url",
                "plex_credential_ref",
                "plex_library_key",
                "plex_windows_root",
                "plex_server_root",
            )
        ):
            from beatneat.db.plex_preparation import start_preparing

            start_preparing(self._session, settings)
        navidrome = settings.media_server_navidrome
        previous = stored.get("media_server_navidrome")
        if (
            isinstance(previous, dict)
            and previous.get("enabled")
            and isinstance(old_url := previous.get("url"), str)
            and old_url
            and (not navidrome.enabled or navidrome.url != old_url)
        ):
            from beatneat.db.navidrome_scan_state import invalidate_scan_attempt

            invalidate_scan_attempt(self._session, old_url)
        if navidrome.enabled and navidrome.url:
            from beatneat.db.navidrome_scan_state import start_scan_tracking

            start_scan_tracking(
                self._session,
                navidrome.url,
                edited=previous != navidrome.model_dump(mode="json"),
            )
        stamp = datetime.now(UTC)
        model.updated_at = stamp
        _apply_process_settings(settings)
        _remember_screen_choices(self._session, settings, stamp)

    def _kept_as_saved(
        self,
        model: AppSettingModel | None,
        readable: ReadableSettings,
        settings: UserSettings,
        chosen: frozenset[str],
    ) -> dict[str, Any]:
        """What the save leaves as it is saved now. A document that can't be read at all is
        kept aside in a row of its own, because the save takes its place."""

        problem = readable.problem
        if model is None:
            return {}
        earlier = self._session.get(AppSettingModel, _MARKS)
        if problem is None and earlier is None:
            return {}
        before = self.parse(model.value)
        marks = {
            key: kind
            for key, kind in self._marks().items()
            if key not in chosen and getattr(before, key) == getattr(settings, key)
        }
        kept = readable.kept(model.value, before, settings)
        if problem and problem.document:
            # The original text stays byte for byte in its own row. Other changes do not
            # turn these stand-ins into choices, even after a second start.
            self._archive(problem.document, model.value, model.updated_at)
            marks = {
                key: "careful"
                for key in SAFE_VALUES
                if key not in chosen and getattr(before, key) == getattr(settings, key)
            }
        elif problem:
            for key in chosen:
                kept.pop(key, None)
            mirror = "musicbrainz_mirror_url"
            if mirror in problem.replaced and mirror not in kept:
                # Do not revive an enabled switch from behind a damaged address.
                kept.pop("musicbrainz_enabled", None)
            stored = json.loads(model.value, parse_constant=str)
            for key in problem.names:
                if key in kept:
                    continue
                original = getattr(before, key, None)
                if key == mirror or (
                    isinstance(original, list) and isinstance(stored.get(key), list)
                ):
                    self._archive(
                        problem.unknown.get(key) or problem.replaced[key],
                        json.dumps({key: stored[key]}),
                        model.updated_at,
                        key,
                    )
                    if key != mirror and original != getattr(settings, key):
                        marks[key] = "list"
        if marks or earlier is not None:
            self._session.merge(
                AppSettingModel(key=_MARKS, value=json.dumps(marks), updated_at=datetime.now(UTC))
            )
        return kept

    def _archive(self, digest: str, raw: str, stamp: datetime, name: str = "") -> None:
        self._session.merge(
            AppSettingModel(
                key=UNREADABLE_DOCUMENT_KEY + (name[:17] + "-" if name else "") + digest,
                value=raw,
                updated_at=stamp,
            )
        )

    def _marks(self) -> dict[str, str]:
        row = self._session.get(AppSettingModel, _MARKS)
        if row is None:
            return {}
        try:
            data = json.loads(row.value)
        except (ValueError, RecursionError):
            return {}
        if not isinstance(data, dict):
            return {}
        return {
            k: v
            for k, v in data.items()
            if k in UserSettings.model_fields and v in ("careful", "list")
        }

    def _advance_browser_review_authorization(self, now: datetime) -> None:
        model = self._session.get(AppSettingModel, BROWSER_REVIEW_AUTHORIZATION_KEY)
        revision = load_browser_review_authorization(self._session) + 1
        value = json.dumps({"revision": revision, "changed_at": now.isoformat()})
        if model is None:
            self._session.add(
                AppSettingModel(key=BROWSER_REVIEW_AUTHORIZATION_KEY, value=value, updated_at=now)
            )
        else:
            model.value = value
            model.updated_at = now


# 0.8.64 (T1015c): the start-up window's choices a save brings, written beside the database
# once that save commits (the desktop, the local web server, the MCP server, a settings import
# and a profile all save here). The window is shown before the database opens and follows that
# file alone until then (ui/startup_launch); the start reconciles it with the saved settings
# after the restore and the compaction (ui/app._prepare_desktop). T1015d: each queued copy
# belongs to the transaction (or savepoint) the save ran in and goes when that or an enclosing
# one is rolled back; a session that joins a connection's own transaction (a rehearsal, which is
# always rolled back) queues none. The sequence is local to the database, so a restore can
# bring an earlier one back. A delayed callback must still match the active database.
_SCREEN_HINT_KEY = "beatneat.startup_screen_hint"
_SCREEN_SEQUENCE_KEY = "startup-screen-sequence-v1"
_SCREEN_SQL = (
    "SELECT value, updated_at, (SELECT value FROM app_settings WHERE key = ?) "
    "FROM app_settings WHERE key = ?"
)
_SCREEN_PARAMETERS = (_SCREEN_SEQUENCE_KEY, USER_SETTINGS_KEY)


@dataclass(frozen=True, slots=True)
class _QueuedHint:
    transaction: SessionTransaction
    folder: Path
    choices: CommittedScreenChoices


@dataclass(frozen=True, slots=True)
class CommittedScreenChoices:
    """The start-up window's choices as the database has them now, with their commit stamp
    (None when no settings were saved yet)."""

    startup_screen: str
    theme: str
    font_size: str
    stamp: str | None
    sequence: int | None
    # What the document holds that this version could not read (0.9.12).
    unread: UnreadSettings | None = dataclasses.field(default=None, compare=False)

    def is_current(self, folder: Path) -> bool:
        """Check the active database under the publication lock, without waiting for a writer.

        The committing session cannot issue another statement in its after-commit hook.
        The read-only connection must never recreate a missing database after a restore.
        """

        if self.sequence is None:
            return False
        uri = sqlite_file_uri(folder / DATABASE_FILE_NAME, mode="ro")
        with closing(sqlite_library.connect(uri, uri=True, timeout=0.0)) as connection:
            row = connection.execute(_SCREEN_SQL, _SCREEN_PARAMETERS).fetchone()
        return self == _screen_choices(*row if row is not None else ())


def screen_hint_stamp(moment: datetime) -> str:
    """The diagnostic timestamp as the hint carries it, UTC to the microsecond."""

    if moment.tzinfo is not None:
        moment = moment.astimezone(UTC).replace(tzinfo=None)
    return moment.isoformat(timespec="microseconds")


def committed_screen_choices(session: Session) -> CommittedScreenChoices:
    """Read the document and its sequence together, including during a concurrent save."""

    row = session.connection().exec_driver_sql(_SCREEN_SQL, _SCREEN_PARAMETERS).first()
    return _screen_choices(*row if row is not None else ())


def _screen_choices(
    document: str | None = None, updated_at: str | None = None, counter: str | None = None
) -> CommittedScreenChoices:
    readable = readable_settings(document)
    settings = readable.settings()
    stamp = screen_hint_stamp(datetime.fromisoformat(updated_at)) if updated_at else None
    # Before the first numbered save, the database can still reconcile its legacy hint.
    sequence: int | None = 0
    if counter is not None:
        sequence = None
        if (
            isinstance(counter, str)
            and len(counter) <= 19
            and counter.isascii()
            and counter.isdecimal()
        ):
            parsed = int(counter)
            if 1 <= parsed <= MAX_SCREEN_SEQUENCE and str(parsed) == counter:
                sequence = parsed
    return CommittedScreenChoices(
        str(settings.startup_screen),
        str(settings.theme),
        str(settings.font_size),
        stamp,
        sequence,
        readable.problem,
    )


def _next_screen_sequence(session: Session, stamp: datetime) -> int | None:
    """Allocate a number in this write. Leave a corrupt or exhausted counter alone."""

    model = AppSettingModel
    current = cast(model.value, Integer)
    change = (
        insert(model)
        .values(key=_SCREEN_SEQUENCE_KEY, value="1", updated_at=stamp)
        .on_conflict_do_update(
            index_elements=[model.key],
            set_={"value": cast(current + 1, String), "updated_at": stamp},
            where=(model.value == cast(current, String))
            & current.between(1, MAX_SCREEN_SEQUENCE - 1),
        )
        .returning(model.value)
    )
    value = session.scalar(change)
    return int(value) if value is not None else None


def _remember_screen_choices(session: Session, settings: UserSettings, stamp: datetime) -> None:
    sequence = _next_screen_sequence(session, stamp)
    folder = _hint_folder(session)
    transaction = session.get_nested_transaction() or session.get_transaction()
    if sequence is None or folder is None or transaction is None:
        return
    queued: list[_QueuedHint] = session.info.setdefault(_SCREEN_HINT_KEY, [])
    queued.append(
        _QueuedHint(
            transaction,
            folder,
            CommittedScreenChoices(
                str(settings.startup_screen),
                str(settings.theme),
                str(settings.font_size),
                screen_hint_stamp(stamp),
                sequence,
            ),
        )
    )


def _hint_folder(session: Session) -> Path | None:
    """The folder of the application database this session writes (a database by another name,
    such as a copy beside it, or one in memory, has no hint; nor has a session joined to a
    connection's own transaction, as a rehearsal is)."""

    try:
        bind = session.get_bind()
    except Exception:  # an unbound session saves nowhere the start-up window looks
        return None
    if isinstance(bind, Connection):
        return None
    url = getattr(bind, "url", None)
    database = sqlite_library.file_of_database(getattr(url, "database", None))
    if database is None or database.name != DATABASE_FILE_NAME:
        return None
    return database.parent


def _within(transaction: SessionTransaction | None, ancestor: SessionTransaction) -> bool:
    while transaction is not None:
        if transaction is ancestor:
            return True
        transaction = transaction.parent
    return False


@event.listens_for(Session, "after_commit")
def _write_screen_hint(session: Session) -> None:
    if session.get_nested_transaction() is not None:
        return  # a savepoint was released: written when the whole transaction commits
    queued: list[_QueuedHint] = session.info.pop(_SCREEN_HINT_KEY, [])
    if not queued:
        return
    latest = queued[-1]
    choices = latest.choices
    with suppress(Exception):  # a copy for the next start: never fails the save
        save_screen_hint(
            latest.folder,
            choices.startup_screen,
            choices.theme,
            choices.font_size,
            stamp=choices.stamp,
            sequence=choices.sequence,
            is_current=lambda: choices.is_current(latest.folder),
        )


@event.listens_for(Session, "after_soft_rollback")
def _forget_rolled_back_screen_hints(
    session: Session, previous_transaction: SessionTransaction
) -> None:
    queued: list[_QueuedHint] | None = session.info.get(_SCREEN_HINT_KEY)
    if queued:
        queued[:] = [item for item in queued if not _within(item.transaction, previous_transaction)]


@event.listens_for(Session, "after_transaction_end")
def _forget_screen_hint(session: Session, transaction: SessionTransaction) -> None:
    # After the commit wrote it; a save closed without a commit writes nothing.
    if transaction.parent is None:
        session.info.pop(_SCREEN_HINT_KEY, None)


def _json_object(text: str | None) -> Mapping[str, object]:
    """A settings document as JSON values (empty when nothing is saved)."""

    document = None if text is None else json.loads(text)
    return document if isinstance(document, dict) else {}


_BROWSER_AUTHORITY_FIELDS = {
    "browser_review_mode",
    "browser_review_job_controls",
    "browser_review_apply_enabled",
    "browser_review_apply_verification",
    "browser_review_apply_preview_minutes",
    "browser_review_apply_verified_minutes",
    "browser_review_full_paths",
}


def _browser_apply_policy(document: Mapping[str, object]) -> tuple[object, ...] | None:
    if document.get("browser_review_mode") != "decisions" or not document.get(
        "browser_review_apply_enabled"
    ):
        return None
    return (
        document.get("browser_review_apply_verification", "hello"),
        document.get("browser_review_apply_preview_minutes", 30),
        document.get("browser_review_apply_verified_minutes", 15),
        document.get("browser_review_full_paths", False),
    )


def _browser_review_authority(document: Mapping[str, object]) -> tuple[str, bool]:
    """Review in a browser's mode, and whether its jobs may be controlled, in ``document``."""

    mode = str(document.get("browser_review_mode") or "off")
    return mode, mode == "decisions" and bool(document.get("browser_review_job_controls"))


def browser_review_sessions_end(before: tuple[str, bool], after: tuple[str, bool]) -> bool:
    """Whether a save from ``before`` to ``after`` (each ``(mode, jobs controllable)``) ends
    every launch and session of Review in a browser (0.8.62 hardening, T0976).

    Any change of the mode does (Off included), and so does a save that takes job control
    away. Turning Control jobs from browser Review on does not: a session never gains a
    permission without a new launch.
    """

    return before[0] != after[0] or (before[1] and not after[1])


def load_browser_review_authorization(session: Session) -> int:
    """Review in a browser's saved authorization revision (0 before the first change).

    It only increases (:meth:`UserSettingsRepository.save`); a running automation server
    binds every browser launch and session to the value it read, and a different value ends
    them (``automation/browser_review/sessions``).
    """

    model = session.get(AppSettingModel, BROWSER_REVIEW_AUTHORIZATION_KEY)
    if model is None:
        return 0
    try:
        document = json.loads(model.value)
    except (TypeError, ValueError):
        return 0
    revision = document.get("revision") if isinstance(document, dict) else None
    return revision if isinstance(revision, int) and revision >= 0 else 0


def _apply_process_settings(settings: UserSettings) -> None:
    """The settings this process's database layer reads at every write (0.8.x, part Z):
    ``database_compression`` (``db/compressed_text``). 0.8.36 (part RC): and the worker
    processes the whole-journal and whole-queue reads use (``worker_processes``)."""

    set_compression_enabled(settings.database_compression == "on")
    from beatneat.application.parallel_work import configure_worker_processes

    configure_worker_processes(settings)


def apply_changed_process_settings(before: UserSettings, after: UserSettings) -> None:
    """Apply ``after``'s process settings only when one differs from ``before`` (0.8.64)."""

    if any(getattr(before, field) != getattr(after, field) for field in PROCESS_SETTINGS_FIELDS):
        _apply_process_settings(after)


class PlexVerificationRepository:
    """Persist only a digest proving which non-secret Plex setup passed a live test."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def load_digest(self) -> str | None:
        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == PLEX_VERIFICATION_KEY)
        )
        if model is None:
            return None
        try:
            payload = json.loads(model.value)
        except (TypeError, json.JSONDecodeError):
            return None
        if not isinstance(payload, dict) or set(payload) != {
            "configuration_digest",
            "verified_at",
        }:
            return None
        digest = payload.get("configuration_digest")
        verified_at = payload.get("verified_at")
        if (
            not isinstance(digest, str)
            or len(digest) != 64
            or any(character not in "0123456789abcdef" for character in digest)
            or not isinstance(verified_at, str)
            or not verified_at
        ):
            return None
        return digest

    def save_digest(self, digest: str) -> None:
        if len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest):
            raise ValueError("Plex verification digest is invalid.")
        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == PLEX_VERIFICATION_KEY)
        )
        if model is None:
            model = AppSettingModel(key=PLEX_VERIFICATION_KEY)
            self._session.add(model)
        now = datetime.now(UTC)
        model.value = json.dumps(
            {
                "configuration_digest": digest,
                "verified_at": now.isoformat(),
            },
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        model.updated_at = now

    def clear(self) -> None:
        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == PLEX_VERIFICATION_KEY)
        )
        if model is not None:
            self._session.delete(model)
